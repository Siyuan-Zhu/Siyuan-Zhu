"""The night's write-once seal and the log of its openings. Fakes only: no store, no model, no network."""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts import choose_music, seal_night
from src.sound import choice
from src.state_store import InMemoryStateStore
from src.zeitgeist import holdout

DAY = "2026-12-19"
NOW = datetime(2026, 12, 20, 4, 5, 6, tzinfo=timezone.utc)
POSTS = ["first post body zzq1", "second post body zzq2", "third post body zzq3"]
EDITION = choose_music.Edition("Kiln", "A small light kept going", POSTS, "daily_run:2026-12-19", ("h1", "h2", "h3"))
ROOT = Path(__file__).resolve().parents[1]


def seal(store, edition=EDITION, **over):
    args = dict(edition=edition, edition_commit="abc123", method_sha256="m" * 64, now=lambda: NOW)
    args.update(over)
    return holdout.seal_night(store, DAY, **args)


def test_seal_writes_once_and_keeps_the_first():
    store = InMemoryStateStore()
    assert seal(store) == "sealed"
    first = store.load_run_record("holdout_seal:" + DAY)
    assert first["kind"] == holdout.KIND and first["post_count"] == 3 and first["sealed_at"] == "2026-12-20T04:05:06+00:00"
    assert seal(store, edition_commit="other") == "exists"
    assert store.load_run_record("holdout_seal:" + DAY) == first


def test_no_edition_writes_nothing():
    store = InMemoryStateStore()
    assert seal(store, edition=None) == "no_posts"
    assert store.load_run_records(kind=holdout.KIND) == []


def test_edition_without_posts_writes_nothing():
    store = InMemoryStateStore()
    empty = choose_music.Edition("Kiln", "phrase", [], "r", ())
    assert seal(store, edition=empty) == "no_posts"
    assert store.load_run_records() == []


def test_document_holds_no_clear_text():
    store = InMemoryStateStore()
    seal(store)
    text = json.dumps(store.load_run_record("holdout_seal:" + DAY), ensure_ascii=False)
    for secret in [EDITION.word, EDITION.phrase, "Quiet Harbour", *POSTS, "h1"]:
        assert secret not in text


def test_posts_hash_ignores_order():
    a, b = InMemoryStateStore(), InMemoryStateStore()
    seal(a)
    reordered = choose_music.Edition("Kiln", "A small light kept going", POSTS[::-1], "r", ("h3", "h2", "h1"))
    seal(b, edition=reordered)
    got = [s.load_run_record("holdout_seal:" + DAY) for s in (a, b)]
    assert got[0]["posts_sha256"] == got[1]["posts_sha256"]
    assert got[0]["post_ids_sha256"] == got[1]["post_ids_sha256"]


def test_posts_hash_changes_with_a_post():
    a, b = InMemoryStateStore(), InMemoryStateStore()
    seal(a)
    seal(b, edition=choose_music.Edition("Kiln", "p", POSTS[:2] + ["changed"], "r", ("h1", "h2", "h3")))
    assert (a.load_run_record("holdout_seal:" + DAY)["posts_sha256"]
            != b.load_run_record("holdout_seal:" + DAY)["posts_sha256"])


SEAL_KEYS = {"kind", "date", "sealed_at", "posts_sha256", "post_count", "post_ids_sha256", "edition_run_id",
             "edition_commit", "method_sha256", "schema_version", "run_id"}


def test_every_record_carries_its_own_name_so_the_take_down_reader_never_takes_it_for_a_hand_made_take_down():
    from src.sound import withdrawn
    store = InMemoryStateStore()
    seal(store)
    holdout.open_sealed(store, DAY, why="debugging", who="me", now=lambda: NOW)
    assert store.load_run_record("holdout_seal:" + DAY)["run_id"] == "holdout_seal:" + DAY
    opens = store.load_run_records(kind=holdout.OPEN_KIND)
    assert len(opens) == 1 and opens[0]["run_id"].startswith("holdout_open:" + DAY + ":")
    assert not withdrawn.checked(store, count_needed=False).unread


def test_a_store_that_cannot_write_fails_the_seal_and_the_opening_and_never_says_exists():
    store = InMemoryStateStore()
    seal(store)
    broken = InMemoryStateStore()
    broken.create_run_record = lambda *a, **k: (_ for _ in ()).throw(OSError("down"))
    with pytest.raises(holdout.NotStored):
        seal(broken)
    store.create_run_record = broken.create_run_record
    with pytest.raises(holdout.NotStored):
        holdout.open_sealed(store, DAY, why="debugging", who="me", now=lambda: NOW)


def test_seal_holds_the_posts_only():
    # The music and the word are written after the seal may run, and a short word's hash is guessable: neither is sealed.
    store = InMemoryStateStore()
    seal(store)
    assert set(store.load_run_record("holdout_seal:" + DAY)) == SEAL_KEYS


def test_open_logs_and_marks_seen():
    store = InMemoryStateStore()
    seal(store)
    assert holdout.sealed_dates(store) == [{"date": DAY, "seen": False}]
    doc = holdout.open_sealed(store, DAY, why="weekly", who="job", now=lambda: NOW)
    assert doc["kind"] == holdout.KIND
    assert holdout.sealed_dates(store) == [{"date": DAY, "seen": False}]
    holdout.open_sealed(store, DAY, why="debugging", who="me", now=lambda: NOW)
    assert holdout.sealed_dates(store) == [{"date": DAY, "seen": True}]
    opens = store.load_run_records(kind=holdout.OPEN_KIND)
    assert len(opens) == 2 and {o["why"] for o in opens} == {"weekly", "debugging"}
    assert all(o["date"] == DAY and o["at"] for o in opens)


def test_open_ids_are_distinct_and_dated():
    store = InMemoryStateStore()
    seal(store)
    for _ in range(3):
        holdout.open_sealed(store, DAY, why="weekly", who="job", now=lambda: NOW)
    assert len(store.load_run_records(kind=holdout.OPEN_KIND)) == 3


def test_open_unsealed_raises_and_writes_nothing():
    store = InMemoryStateStore()
    with pytest.raises(LookupError):
        holdout.open_sealed(store, DAY, why="x", who="y", now=lambda: NOW)
    assert store.load_run_records() == []


def test_sealed_dates_sorted():
    store = InMemoryStateStore()
    for day in ("2026-12-19", "2026-12-17", "2026-12-18"):
        holdout.seal_night(store, day, edition=EDITION, edition_commit="c", method_sha256="m", now=lambda: NOW)
    assert [row["date"] for row in holdout.sealed_dates(store)] == ["2026-12-17", "2026-12-18", "2026-12-19"]


def test_method_sha_follows_the_method_files(tmp_path):
    for name in holdout.METHOD_FILES:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, target)
    before = holdout.method_sha256(tmp_path)
    assert before == holdout.method_sha256(ROOT)
    (tmp_path / holdout.METHOD_FILES[2]).write_text("changed\n")
    assert holdout.method_sha256(tmp_path) != before


def _git(cwd, *args):
    import subprocess
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def test_method_sha_at_a_commit_ignores_the_checkout(tmp_path):
    # The night was made by the code of its edition commit; a merge after it must not change the seal's method.
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.invalid")
    _git(tmp_path, "config", "user.name", "t")
    for name in holdout.METHOD_FILES:
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("one " + name + "\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "a")
    first = _git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / holdout.METHOD_FILES[2]).write_text("two\n")
    _git(tmp_path, "commit", "-qam", "b")
    second = _git(tmp_path, "rev-parse", "HEAD")
    at_first = holdout.method_sha256_at(tmp_path, first)
    assert at_first != holdout.method_sha256_at(tmp_path, second)
    (tmp_path / holdout.METHOD_FILES[0]).write_text("uncommitted\n")
    assert holdout.method_sha256_at(tmp_path, first) == at_first


def test_method_sha_at_an_unknown_commit_fails(tmp_path):
    _git(tmp_path, "init", "-q")
    with pytest.raises(Exception):
        holdout.method_sha256_at(tmp_path, "f" * 40)


# the script


@pytest.fixture
def wired(monkeypatch):
    store = InMemoryStateStore()
    monkeypatch.setattr(seal_night, "build_store", lambda: store)
    monkeypatch.setattr(seal_night, "git_commit", lambda root: "abc123")
    monkeypatch.setattr(seal_night.holdout, "method_sha256_at", lambda root, commit: "m" * 64)
    monkeypatch.setattr(seal_night.choose_music, "read_edition", lambda s, day: EDITION)
    monkeypatch.setattr(seal_night, "today_new_york", lambda: DAY)
    return store


def test_script_bad_date_exits_non_zero(wired, capsys):
    assert seal_night.main(["not-a-date"]) != 0
    assert capsys.readouterr().out == ""
    assert wired.load_run_records() == []


def test_script_prints_one_word(wired, capsys):
    assert seal_night.main([DAY]) == 0
    assert capsys.readouterr().out == "sealed\n"
    assert seal_night.main([DAY]) == 0
    assert capsys.readouterr().out == "exists\n"


def test_script_archive_missing_fails_and_writes_nothing(wired, monkeypatch, capsys):
    # A read error must not pass for an empty night: the night would be lost from the holdout for good.
    def stop(store, day):
        raise choice.Stop("archive_missing")
    monkeypatch.setattr(seal_night.choose_music, "read_edition", stop)
    assert seal_night.main([DAY]) == 1
    seen = capsys.readouterr()
    assert seen.out == "" and seen.err == "failed Stop\n"
    assert wired.load_run_records() == []


def test_script_takes_the_feed_commit_when_given(wired, monkeypatch):
    def no_git(root):
        raise AssertionError("git asked although the commit was given")
    monkeypatch.setattr(seal_night, "git_commit", no_git)
    assert seal_night.main([DAY, "--commit", "f" * 40]) == 0
    assert wired.load_run_record("holdout_seal:" + DAY)["edition_commit"] == "f" * 40


def test_script_refuses_a_commit_that_is_not_a_sha(wired, capsys):
    assert seal_night.main([DAY, "--commit", "main; rm"]) == 2
    assert wired.load_run_records() == []


def test_script_no_edition_prints_no_posts(wired, monkeypatch, capsys):
    def stop(store, day):
        raise choice.Stop("no_new_edition")
    monkeypatch.setattr(seal_night.choose_music, "read_edition", stop)
    assert seal_night.main([DAY]) == 0
    assert capsys.readouterr().out == "no_posts\n"
    assert wired.load_run_records() == []


def test_script_failure_prints_only_the_type(monkeypatch, capsys):
    def boom():
        raise KeyError("sk-secret-looking-value post text here")
    monkeypatch.setattr(seal_night, "today_new_york", lambda: DAY)
    monkeypatch.setattr(seal_night, "build_store", boom)
    assert seal_night.main([DAY]) == 1
    seen = capsys.readouterr()
    assert seen.out == "" and seen.err == "failed KeyError\n"
    assert "secret" not in seen.out + seen.err


def test_the_script_refuses_without_the_private_store(monkeypatch, capsys):
    monkeypatch.setattr(seal_night, "today_new_york", lambda: DAY)
    monkeypatch.delenv("STATE_STORE_BACKEND", raising=False)
    assert seal_night.main(["2026-12-19"]) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert "StoreNotConfigured" in out.err


# fix 1: a night whose intake rows are missing is not sealed, and says so


def missing(found):
    return choose_music.Edition("Kiln", "A small light kept going", POSTS[:found], "daily_run:2026-12-19",
                                ("h1", "h2", "h3")[:found], expected=3)


@pytest.mark.parametrize("found", [0, 2])
def test_missing_intake_rows_are_not_sealed_and_leave_a_counts_only_record(found):
    store = InMemoryStateStore()
    assert seal(store, edition=missing(found)) == "intake_missing"
    assert store.load_run_records(kind=holdout.KIND) == []
    assert store.load_run_record("holdout_seal:" + DAY) is None
    record = store.load_run_record(holdout.INTAKE_MISSING_ID + ":" + DAY)
    assert record == {"kind": holdout.INTAKE_MISSING_KIND, "status": "intake_missing", "date": DAY, "expected": 3,
                      "found": found, "edition_run_id": "daily_run:2026-12-19", "run_id": holdout.INTAKE_MISSING_ID + ":" + DAY}
    text = json.dumps(record)
    assert not any(s in text for s in [*POSTS, "h1", "Kiln"])
    assert holdout.sealed_dates(store) == []


def test_a_complete_intake_still_seals():
    store = InMemoryStateStore()
    full = choose_music.Edition("Kiln", "p", POSTS, "r", ("h1", "h2", "h3"), expected=3)
    assert seal(store, edition=full) == "sealed"
    assert store.load_run_record(holdout.INTAKE_MISSING_ID + ":" + DAY) is None


def test_script_missing_intake_prints_the_reason_and_exits_with_its_own_code(wired, monkeypatch, capsys):
    monkeypatch.setattr(seal_night.choose_music, "read_edition", lambda s, day: missing(2))
    assert seal_night.main([DAY]) == seal_night.EXIT_INTAKE_MISSING == 3
    assert capsys.readouterr().out == "[seal_night] intake_missing expected=3 found=2\n"
    assert wired.load_run_records(kind=holdout.KIND) == []


def test_script_no_new_edition_stays_a_quiet_no_posts_with_no_intake_record(wired, monkeypatch, capsys):
    def stop(store, day):
        raise choice.Stop("no_new_edition")
    monkeypatch.setattr(seal_night.choose_music, "read_edition", stop)
    assert seal_night.main([DAY]) == 0
    assert capsys.readouterr().out == "no_posts\n"
    assert wired.load_run_records() == []


def test_script_missing_intake_with_a_failed_record_write_still_prints_the_reason_first(wired, monkeypatch, capsys):
    monkeypatch.setattr(seal_night.choose_music, "read_edition", lambda s, day: missing(2))
    printed_at_write = []

    def refuse(*args, **kwargs):
        printed_at_write.append(capsys.readouterr().out)
        raise OSError("down")
    monkeypatch.setattr(wired, "create_run_record", refuse)
    assert seal_night.main([DAY]) == 1
    assert printed_at_write == ["[seal_night] intake_missing expected=3 found=2\n"]
    seen = capsys.readouterr()
    assert seen.out == "" and seen.err == "failed NotStored\n"


def archive_without_the_row_of(monkeypatch, url_hash):
    real = choose_music._archive_parts

    def parts(store, meta_id):
        got = real(store, meta_id)
        got["intake_rows"] = [row for row in got["intake_rows"] if row["url_hash"] != url_hash]
        return got
    monkeypatch.setattr(choose_music, "_archive_parts", parts)


ARCHIVED = ["one\nfirst body", "two\nsecond body", "three\nthird body"]


def test_the_real_read_edition_counts_the_posts_the_group_names(monkeypatch):
    from tests.test_choose_music import seed as seed_archive
    store = InMemoryStateStore()
    seed_archive(store, day=DAY, posts=ARCHIVED)
    archive_without_the_row_of(monkeypatch, "h2")
    edition = choose_music.read_edition(store, DAY)
    assert edition.expected == 3 and len(edition.posts) == 2 and edition.post_ids == ("h0", "h1")


def test_script_through_the_real_read_edition_ends_in_intake_missing(monkeypatch, capsys):
    from tests.test_choose_music import seed as seed_archive
    store = InMemoryStateStore()
    seed_archive(store, day=DAY, posts=ARCHIVED)
    archive_without_the_row_of(monkeypatch, "h2")
    monkeypatch.setattr(seal_night, "build_store", lambda: store)
    monkeypatch.setattr(seal_night, "today_new_york", lambda: DAY)
    monkeypatch.setattr(seal_night, "git_commit", lambda root: "abc123")
    monkeypatch.setattr(seal_night.holdout, "method_sha256_at", lambda root, commit: "m" * 64)
    assert seal_night.main([DAY]) == 3
    assert capsys.readouterr().out == "[seal_night] intake_missing expected=3 found=2\n"
    assert store.load_run_record("holdout_seal:" + DAY) is None
    assert store.load_run_record(holdout.INTAKE_MISSING_ID + ":" + DAY)["found"] == 2


def test_today_in_new_york_follows_the_zone_not_utc():
    from datetime import datetime, timezone
    assert seal_night.today_new_york(datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc)) == "2026-12-19"
    assert seal_night.today_new_york(datetime(2026, 12, 20, 5, 0, tzinfo=timezone.utc)) == "2026-12-20"


def test_intake_gap_is_the_one_place_that_says_posts_are_missing():
    assert holdout.intake_gap(missing(2)) == (3, 2)
    assert holdout.intake_gap(missing(0)) == (3, 0)
    assert holdout.intake_gap(missing(3)) is None
    assert holdout.intake_gap(None) is None
    assert holdout.intake_gap(choose_music.Edition("Kiln", "p", [], "r", (), expected=0)) is None  # only Instagram posts: no_posts
    assert holdout.intake_gap(EDITION) is None  # expected not known


def test_missing_intake_is_decided_before_any_git_lookup(wired, monkeypatch, capsys):
    monkeypatch.setattr(seal_night.choose_music, "read_edition", lambda s, day: missing(2))

    def no_git(*args):
        raise RuntimeError("no feed history")
    monkeypatch.setattr(seal_night, "git_commit", no_git)
    monkeypatch.setattr(seal_night.holdout, "method_sha256_at", no_git)
    assert seal_night.main([DAY, "--commit", "e" * 40]) == 3
    assert seal_night.main([DAY]) == 3
    assert capsys.readouterr().out == "[seal_night] intake_missing expected=3 found=2\n" * 2
    assert wired.load_run_record(holdout.INTAKE_MISSING_ID + ":" + DAY)["found"] == 2
    assert wired.load_run_record("holdout_seal:" + DAY) is None


def test_an_intake_missing_record_that_exists_is_left_alone_and_still_exits_3(wired, monkeypatch, capsys):
    monkeypatch.setattr(seal_night.choose_music, "read_edition", lambda s, day: missing(1))
    assert seal_night.main([DAY]) == 3
    first = wired.load_run_record(holdout.INTAKE_MISSING_ID + ":" + DAY)
    monkeypatch.setattr(seal_night.choose_music, "read_edition", lambda s, day: missing(2))
    assert seal_night.main([DAY]) == 3
    assert wired.load_run_record(holdout.INTAKE_MISSING_ID + ":" + DAY) == first and first["found"] == 1
    assert capsys.readouterr().out.splitlines()[-1] == "[seal_night] intake_missing expected=3 found=2"


# fix 2: a past night is never sealed with a later commit


def test_script_past_date_without_a_commit_refuses_and_never_asks_git(wired, monkeypatch, capsys):
    monkeypatch.setattr(seal_night, "today_new_york", lambda: "2026-12-21")
    def no_git(root):
        raise AssertionError("the newest commit may be later than the night")
    monkeypatch.setattr(seal_night, "git_commit", no_git)
    assert seal_night.main([DAY]) == 2
    assert capsys.readouterr().out == ""
    assert wired.load_run_records() == []


def test_script_past_date_with_a_commit_names_that_commit(wired, monkeypatch):
    monkeypatch.setattr(seal_night, "today_new_york", lambda: "2026-12-21")
    assert seal_night.main([DAY, "--commit", "e" * 40]) == 0
    assert wired.load_run_record("holdout_seal:" + DAY)["edition_commit"] == "e" * 40


# fix 3: an existing seal that differs from tonight's is reported


def test_a_seal_that_exists_with_other_posts_is_exists_differs_and_stays():
    store = InMemoryStateStore()
    assert seal(store) == "sealed"
    first = store.load_run_record("holdout_seal:" + DAY)
    changed = choose_music.Edition("Kiln", "p", POSTS[:2] + ["changed"], "daily_run:2026-12-19", ("h1", "h2", "h3"))
    assert seal(store, edition=changed) == "exists_differs"
    assert store.load_run_record("holdout_seal:" + DAY) == first


def test_a_seal_that_exists_from_another_edition_run_is_exists_differs():
    store = InMemoryStateStore()
    seal(store)
    other = choose_music.Edition("Kiln", "p", POSTS, "daily_run:2026-12-19:attempt2", ("h1", "h2", "h3"))
    assert seal(store, edition=other) == "exists_differs"


def test_script_exists_differs_prints_the_words_and_exits_with_its_own_code(wired, monkeypatch, capsys):
    assert seal_night.main([DAY]) == 0
    capsys.readouterr()
    other = choose_music.Edition("Kiln", "p", POSTS[:2] + ["changed"], "daily_run:2026-12-19", ("h1", "h2", "h3"))
    monkeypatch.setattr(seal_night.choose_music, "read_edition", lambda s, day: other)
    assert seal_night.main([DAY]) == seal_night.EXIT_EXISTS_DIFFERS == 4
    assert capsys.readouterr().out == "exists_differs\n"
