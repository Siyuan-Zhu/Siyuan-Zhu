"""The step that makes the public state right, against real git and a bare remote. Rows T2, T4 and P1 to P7 of its spec."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from scripts import make_music_right as entry
from src.sound import handover, public_state, withdrawn
from src.sound.public_state import BOT_EMAIL, FOLDER, PIECE_FILES, make_right
from src.state_store import InMemoryStateStore
from tests import listen_records
from scripts.choose_music import Edition, build_files
from tests.test_choose_music import Bytes, live
from tests.test_sound_join_wiring import listening_root

ROOT = Path(__file__).resolve().parents[1]
NIGHTS = ("2024-05-01", "2026-12-18", "2026-12-19")  # the first is far older than the 180 nights of the site
GONE, STAYS = "Gone Maker", "Other Maker"


@pytest.fixture(autouse=True)
def own_git_only(monkeypatch, tmp_path):
    """Nothing of the machine's own git setup, and no address in the environment: the step must bring its own."""
    for name, value in {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path)}.items():
        monkeypatch.setenv(name, value)


def git(where, *args, check=True):
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=somebody@example.test", *args], cwd=where, capture_output=True)
    assert not check or done.returncode == 0, (args, done.stderr)
    return done.stdout.decode()


def page(night, maker=GONE, track=1):
    url = f"https://www.jamendo.com/track/{track}"
    return {"schema_version": 1, "date": night, "word": "Lantern", "piece": {"title": "Quiet", "maker": maker, "source": "Jamendo", "url": url, "date": night},
            "recording": {"address": f"https://prod-1.storage.jamendo.com/?trackid={track}&format=mp32", "seconds": 200, "shape": None}, "plates": {}}


class World:
    """A bare remote, the job's checkout, and the clone of somebody else."""

    def __init__(self, base):
        self.bare, self.work, self.other = base / "remote.git", base / "work", base / "other"
        git(base, "init", "-q", "--bare", "-b", "main", str(self.bare))
        git(base, "clone", "-q", str(self.bare), str(self.other))
        git(self.other, "checkout", "-q", "-b", "main")
        self.put({"README.md": "the edition", **{f"{FOLDER}/{night}.json": page(night, track=number) for number, night in enumerate(NIGHTS, 1)},
                  **{f"{FOLDER}/{night}{end}": night + end for night in NIGHTS for end in (".webp", "-dark.webp")}})
        git(base, "clone", "-q", str(self.bare), str(self.work))
        self.store = InMemoryStateStore()
        withdrawn.first_count(self.store)

    def put(self, files):
        """Somebody else's push to the branch: each path with a text, an object, or None to take it away."""
        if git(self.bare, "branch"):
            git(self.other, "pull", "-q", "--rebase", "origin", "main")
        for path, content in files.items():
            target = self.other / path
            if content is None:
                target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content if isinstance(content, bytes) else content.encode() if isinstance(content, str) else public_state.public_json(content))
        git(self.other, "add", "-A")
        git(self.other, "commit", "-qm", "somebody else")
        git(self.other, "push", "-q", "-u", "origin", "main")

    def record_files(self, night, maker=GONE, track=3):
        held = page(night, maker, track)
        return {PIECE_FILES[0]: held["piece"], PIECE_FILES[1]: {"date": night, "url": held["piece"]["url"], "stream_url": held["recording"]["address"]}}

    def take_down(self, name="a", **record):
        withdrawn.take_down(self.store, f"withdrawn:{name}", {"kind": "music_withdrawn", "date": "2026-12-01", "track": None, "maker": None, **record})

    def head(self):
        return git(self.bare, "rev-parse", "main").strip()

    def subjects(self):
        return git(self.bare, "log", "--format=%s", "main").splitlines()

    def paths(self):
        return set(git(self.bare, "ls-tree", "-r", "--name-only", "main").split())

    def show(self, night):
        return json.loads(git(self.bare, "show", f"main:{FOLDER}/{night}.json"))

    def makers(self):
        return {night: (self.show(night)["piece"] or {}).get("maker") for night in NIGHTS if f"{FOLDER}/{night}.json" in self.paths()}

    def checkout(self):
        """Everything of the job's checkout that a step could spoil."""
        return git(self.work, "rev-parse", "HEAD"), git(self.work, "status", "--porcelain"), git(self.work, "stash", "list"), {
            str(path): path.read_bytes() for path in sorted(self.work.rglob("*")) if path.is_file() and ".git" not in path.parts}

    def right(self, **kwargs):
        return make_right(self.work, self.store, **kwargs)


@pytest.fixture(scope="module")
def first_world(tmp_path_factory):
    """Made once, and copied for each test: the many calls of git that make it are the slow part."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        return World(tmp_path_factory.mktemp("world"))


def copied(first, base):
    made = copy.copy(first)
    for name in ("bare", "work", "other"):
        setattr(made, name, base / getattr(first, name).name)
        shutil.copytree(getattr(first, name), getattr(made, name))
    for clone in (made.work, made.other):
        git(clone, "remote", "set-url", "origin", str(made.bare))
    made.store = copy.deepcopy(first.store)
    return made


@pytest.fixture
def world(first_world, tmp_path):
    return copied(first_world, tmp_path)


class Runner:
    """git as it is, with a fault or an event at the first call of a verb. A fault is a code, an error, or a function."""

    def __init__(self, verb, fault, after=False, always=False):
        self.verb, self.fault, self.after, self.always, self.verbs = verb, fault, after, always, []

    def __call__(self, command, **kwargs):
        self.verbs.append(command[1])
        if command[1] != self.verb or not self.always and self.verbs.count(self.verb) > 1:
            return subprocess.run(command, **kwargs)
        if self.after:
            subprocess.run(command, **kwargs)
        if callable(self.fault) and not isinstance(self.fault, type):
            self.fault()
            return subprocess.run(command, **kwargs)
        if isinstance(self.fault, type):
            raise self.fault(command, 1) if issubclass(self.fault, subprocess.SubprocessError) else self.fault("private text: no space left")
        return subprocess.CompletedProcess(command, self.fault, b"", b"private text: no space left on device")


# P3, P4: take-downs


def test_all_nights_that_a_take_down_names_go_silent_in_one_commit_however_old_and_the_rest_of_each_page_stays(world):
    world.put({f"{FOLDER}/{NIGHTS[1]}.json": page(NIGHTS[1], STAYS, 2), **world.record_files(NIGHTS[2])})
    before, commits = {night: world.show(night) for night in NIGHTS}, len(world.subjects())
    world.take_down(names="maker", maker=GONE)
    report = world.right()
    assert report.line() == "music_public=main_clean silenced=2 added=0 unclear=0" and len(world.subjects()) == commits + 1
    assert world.makers() == {NIGHTS[0]: None, NIGHTS[1]: STAYS, NIGHTS[2]: None} and not set(PIECE_FILES) & world.paths()
    for night in (NIGHTS[0], NIGHTS[2]):
        assert world.show(night) == {**before[night], "piece": None, "recording": None}


def test_with_no_take_down_a_night_of_any_age_stays_and_no_commit_is_made(world):
    head = world.head()
    assert world.right().line() == "music_public=main_clean silenced=0 added=0 unclear=0" and world.head() == head


def test_a_take_down_of_a_page_takes_its_three_files_and_no_music_of_another_night(world):
    world.put({f"{FOLDER}/{NIGHTS[1]}.json": page(NIGHTS[1], GONE, 3)})
    world.store.save_run_record("withdrawn:x", {"kind": "page_withdrawn", "date": NIGHTS[2], "track": page(NIGHTS[2], track=3)["piece"]["url"], "maker": GONE})
    assert not world.right().trouble
    assert not [path for path in world.paths() if NIGHTS[2] in path]
    assert world.makers() == {NIGHTS[0]: GONE, NIGHTS[1]: GONE}


@pytest.mark.parametrize("spoilt", ["{", "[]", '{"piece": 1, "piece": 2}', "[" * 20000])
def test_a_night_that_cannot_be_read_is_reported_and_holds_up_no_other(world, spoilt):
    world.put({f"{FOLDER}/{NIGHTS[0]}.json": spoilt})
    world.take_down(names="maker", maker=GONE)
    assert world.right().trouble == {"file_unreadable"}
    assert world.show(NIGHTS[1])["piece"] is None and world.show(NIGHTS[2])["piece"] is None


def test_a_night_that_cannot_be_read_goes_whole_when_it_is_named_itself(world):
    world.put({f"{FOLDER}/{NIGHTS[0]}.json": "{"})
    world.take_down(names="night", date=NIGHTS[0])
    assert not world.right().trouble and not [path for path in world.paths() if NIGHTS[0] in path]


@pytest.mark.parametrize("lost", [".webp", "-dark.webp"])
def test_a_night_without_one_of_its_plates_still_loses_a_piece_that_is_named(world, lost):
    world.put({f"{FOLDER}/{NIGHTS[0]}{lost}": None})
    world.take_down(names="track", track="https://www.jamendo.com/track/1")
    assert not world.right().trouble and world.show(NIGHTS[0])["piece"] is None


@pytest.mark.parametrize("spoilt", PIECE_FILES)
def test_a_record_file_that_cannot_be_read_does_not_shield_the_other(world, spoilt):
    world.put({**world.record_files(NIGHTS[2]), spoilt: "{"})
    world.take_down(names="track", track="https://www.jamendo.com/track/3")
    assert world.right().trouble == {"file_unreadable"}
    assert not set(PIECE_FILES) & world.paths()
    assert not world.right().trouble


def test_a_recording_that_stands_alone_is_named_by_its_own_address(world):
    world.put({f"{FOLDER}/{NIGHTS[0]}.json": {**page(NIGHTS[0]), "piece": None}})
    world.take_down(names="track", track="https://www.jamendo.com/track/1")
    world.right()
    assert world.show(NIGHTS[0])["recording"] is None


def test_a_take_down_of_the_page_under_the_same_name_leaves_the_maker_taken_down(world):
    world.take_down(NIGHTS[2], names="maker", maker=GONE)
    withdrawn.take_down(world.store, f"withdrawn:{NIGHTS[2]}", {"kind": "page_withdrawn", "date": NIGHTS[2]})
    assert not world.right().trouble and world.makers() == {NIGHTS[0]: None, NIGHTS[1]: None}


def test_a_take_down_that_names_nothing_is_trouble_and_the_others_are_still_answered(world):
    world.take_down("a", names="photograph")
    world.take_down("b", names="night", date=NIGHTS[0])
    assert world.right().trouble == {"take_down_without_a_name"} and world.makers()[NIGHTS[0]] is None


def test_an_entry_of_an_unknown_kind_stops_the_music_is_named_in_the_line_and_the_next_start_after_its_undo_goes_on(world):
    nights = with_lost_music(world, 1)
    world.take_down("b", names="track", track="https://www.jamendo.com/track/1")
    world.store.save_run_record("withdrawn:2026-01-02", {"run_id": "withdrawn:2026-01-02", "kind": "music_withdrawm", "date": "2026-01-02"})
    for _ in range(2):
        report = world.right(music=True, pages=True)
        assert report.line().startswith("music_public=trouble:take_down_without_a_name ") and " stopped_by=withdrawn:2026-01-02" in report.line()
        assert world.show(NIGHTS[0])["piece"] is None and world.show(nights[0])["piece"] is None  # a take-down with a name is still answered
    assert withdrawn.undo(world.store, "withdrawn:2026-01-02", by="the owner")
    report = world.right(music=True, pages=True)
    assert not report.trouble and report.added == {nights[0]} and "stopped_by" not in report.line()
    assert world.show(NIGHTS[0])["piece"] is None and world.store.load_run_record("withdrawn:2026-01-02")["kind"] == "music_withdrawm"


def test_only_a_name_of_the_tool_s_own_forms_is_shown_in_the_public_line(world):
    shown = ["withdrawn:2026-01-02", "withdrawn:2026-01-02:3", "withdrawn:all-jamendo"]
    for name in (*shown, "withdrawn:some-person", "withdrawn:2026-01-02:some-person", "withdrawn:2026-01-02:" + "5" * 10, "by-request-7"):
        world.store.save_run_record(name, {"run_id": name, "kind": "of_a_new_kind"})
    for number, name in enumerate(("withdrawn:Some Person's name", "withdrawn:x\n::error::", ["withdrawn:2026-01-02"])):
        world.store.save_run_record(f"withdrawn:{number}", {"run_id": name, "kind": "page_withdrawn"})
    assert world.right().line().endswith(" stopped_by=unnamed," + ",".join(shown))


@pytest.mark.parametrize("told", [{"kind": "music_withdrawm"}, {"names": "photograph"}], ids=["an unknown kind", "names nothing"])
def test_a_copy_that_holds_the_name_of_a_real_take_down_is_not_shown_under_that_name(world, told):
    world.take_down("2026-12-01", names="maker", maker=GONE)
    copied_entry = {**world.store.load_run_record("withdrawn:2026-12-01"), **told}
    world.store.save_run_record("withdrawn:2026-12-02", copied_entry)
    assert world.right().line().endswith(" stopped_by=unnamed")
    world.store.delete_run_record("withdrawn:2026-12-02")  # made by hand, so it is mended by hand
    assert world.right().line().startswith("music_public=main_clean ") and withdrawn.checked(world.store).makers == {GONE.casefold()}


# T2: a list that is not trusted


@pytest.mark.parametrize("how,code", [("empty", "take_downs_missing"), ("no count", "take_downs_not_counted"), ("down", "take_downs_unread")])
def test_a_list_that_is_not_trusted_changes_nothing_and_asks_git_nothing(world, how, code):
    world.take_down(names="maker", maker=GONE)  # the first one, and no start has read it yet
    if how == "empty":
        world.store.load_run_records = lambda **_: []
    elif how == "no count":
        world.store.delete_run_record(withdrawn.COUNT_ID)
    else:
        world.store.load_run_records = lambda **_: (_ for _ in ()).throw(RuntimeError("private text"))
    head, asked = world.head(), Runner("", 0)
    assert world.right(run=asked).line() == f"music_public=trouble:{code} silenced=0 added=0 unclear=0"
    assert world.head() == head and asked.verbs == []


# P1: the checkout, and the commits of others


def with_waiting_work(world):
    """The job's checkout holds a commit of somebody else that was never pushed, and a change that is in no commit."""
    (world.work / "README.md").write_text("waiting", encoding="utf-8")
    git(world.work, "commit", "-qam", "waits")
    (world.work / "README.md").write_text("not in a commit", encoding="utf-8")
    (world.work / PIECE_FILES[0]).write_text("tonight's, not pushed", encoding="utf-8")


def test_the_step_never_sends_or_drops_a_commit_of_somebody_else_and_never_touches_the_checkout(world):
    with_waiting_work(world)
    world.take_down(names="maker", maker=GONE)
    before, head = world.checkout(), world.head()
    assert not world.right().trouble and set(world.makers().values()) == {None}
    assert world.checkout() == before and git(world.bare, "show", "main:README.md") == "the edition"
    assert git(world.bare, "log", "--format=%ae %P", f"{head}..main").split() == [BOT_EMAIL, head]


def test_a_push_that_is_refused_leaves_no_commit_and_no_file_behind(world):
    with_waiting_work(world)
    world.take_down(names="maker", maker=GONE)
    before, head, refused = world.checkout(), world.head(), Runner("push", 1, always=True)
    assert world.right(run=refused).trouble == {"push_failed"} and refused.verbs.count("push") == public_state.ATTEMPTS
    assert world.checkout() == before and world.head() == head
    assert not world.right().trouble and set(world.makers().values()) == {None}


# P2: the branch moves, the answer is lost


def test_when_the_branch_moves_during_the_push_the_state_is_worked_out_again_on_the_new_one(world):
    world.put({f"{FOLDER}/{NIGHTS[0]}.json": page(NIGHTS[0], STAYS, 1)})
    world.take_down(names="maker", maker=GONE)
    moved = Runner("push", lambda: world.put({"README.md": "newer", f"{FOLDER}/{NIGHTS[0]}.json": page(NIGHTS[0], GONE, 9)}))
    assert not world.right(run=moved).trouble
    assert set(world.makers().values()) == {None} and git(world.bare, "show", "main:README.md") == "newer"
    assert "rebase" not in moved.verbs and "pull" not in moved.verbs


@pytest.mark.parametrize("answer", [1, subprocess.TimeoutExpired])
def test_a_push_whose_answer_was_lost_is_seen_on_the_branch_and_not_made_twice(world, answer):
    world.take_down(names="maker", maker=GONE)
    commits = len(world.subjects())
    assert not world.right(run=Runner("push", answer, after=True)).trouble and len(world.subjects()) == commits + 1


def test_a_push_whose_answer_was_lost_counts_as_made_even_when_the_branch_has_moved_on_since(world):
    world.take_down(names="maker", maker=GONE)
    seen = []

    def lost(command, **kwargs):
        done = subprocess.run(command, **kwargs)
        if command[1] == "push" and not seen.append(1) and len(seen) == 1:
            world.put({"README.md": "newer"})
            return subprocess.CompletedProcess(command, 1, b"", b"the answer was lost")
        return done

    commits = len(world.subjects())
    assert not world.right(run=lost).trouble and len(seen) == 1 and len(world.subjects()) == commits + 2
    assert set(world.makers().values()) == {None} and git(world.bare, "show", "main:README.md") == "newer"


@pytest.mark.parametrize("arrived", [True, False])
def test_a_fetch_that_fails_after_the_push_is_no_proof_that_it_arrived(world, arrived):
    world.take_down(names="maker", maker=GONE)
    seen = []

    def gone(command, **kwargs):
        seen.append(command[1])
        if "push" in seen and command[1] == "fetch" or command[1] == "push" and not arrived:
            return subprocess.CompletedProcess(command, 1, b"", b"private text")
        return subprocess.run(command, **kwargs)

    report = world.right(run=gone)
    assert report.trouble == {"git"} and not report.silenced and "main_clean" not in report.line()
    assert not world.right().trouble and set(world.makers().values()) == {None}


# P5, P6


def test_a_commit_that_would_change_any_other_path_is_never_made(world):
    branch = public_state.Branch(world.work, subprocess.run, lambda: 60)
    branch.fetch()
    for path in ("README.md", "data/pulse_feed.json", f"{FOLDER}/notes.json", f"{FOLDER}/a/{NIGHTS[0]}.json", "data/listen/2026-13-01.json"):
        with pytest.raises(public_state.Trouble) as stop:
            branch.push({path: b"x", f"{FOLDER}/{NIGHTS[0]}.json": b"x"}, "m", lambda: None)
        assert stop.value.code == "wrong_paths"


@pytest.mark.parametrize("named", [NIGHTS[0], NIGHTS[1]], ids=["the same night", "another night"])
def test_a_stray_file_is_trouble_of_its_own_night_and_holds_up_no_take_down(world, named):
    stray = f"{FOLDER}/{NIGHTS[0]}.json.bak"
    world.put({stray: "by hand", f"{FOLDER}/notes.txt": "of no night"})
    withdrawn.take_down(world.store, "withdrawn:x", {"kind": "page_withdrawn", "date": named})
    world.take_down(names="night", date=NIGHTS[2])
    assert world.right().line() == f"music_public=trouble:stray_file:{NIGHTS[0]} silenced=2 added=0 unclear=0"
    assert [path for path in world.paths() if named in path] == ([stray] if named == NIGHTS[0] else []) and world.makers()[NIGHTS[2]] is None


def test_main_clean_is_said_of_main_alone_and_another_branch_is_made_right_and_named_as_trouble(world):
    git(world.work, "checkout", "-q", "-b", "try", "main")
    git(world.work, "push", "-q", "-u", "origin", "try")
    world.take_down(names="night", date=NIGHTS[2])
    assert world.right().line() == "music_public=trouble:not_main silenced=1 added=0 unclear=0"
    assert world.makers()[NIGHTS[2]] == GONE and git(world.bare, "log", "-1", "--format=%s", "try").startswith("Take the music out")


def test_a_night_that_is_silent_already_in_whatever_form_gives_no_commit(world):
    silent = {**page(NIGHTS[0]), "piece": None, "recording": None}
    world.put({f"{FOLDER}/{NIGHTS[0]}.json": json.dumps(silent, ensure_ascii=False, indent=2) + "\n", f"{FOLDER}/{NIGHTS[1]}.json": json.dumps(silent),
               f"{FOLDER}/{NIGHTS[2]}.json": page(NIGHTS[2], STAYS, 3)})
    world.take_down(names="maker", maker=GONE)
    head = world.head()
    assert world.right().line() == "music_public=main_clean silenced=0 added=0 unclear=0" and world.head() == head


def test_a_second_start_changes_nothing(world):
    world.take_down(names="maker", maker=GONE)
    world.right()
    head = world.head()
    assert not world.right().silenced and world.head() == head


# P7: faults


@pytest.mark.parametrize("verb,fault", [*((verb, 128) for verb in ("rev-parse", "fetch", "ls-tree", "cat-file", "read-tree", "hash-object",
                                                                  "update-index", "write-tree", "diff-tree", "commit-tree")),
                                        ("hash-object", OSError), ("fetch", subprocess.TimeoutExpired)])
def test_a_fault_of_git_or_a_full_disk_changes_nothing_and_shows_one_fixed_word(world, verb, fault):
    world.take_down(names="maker", maker=GONE)
    head, before = world.head(), world.checkout()
    assert world.right(run=Runner(verb, fault, always=True)).line().startswith("music_public=trouble:git silenced=")
    assert world.head() == head and world.checkout() == before
    assert not world.right(run=Runner(verb, fault)).trouble and set(world.makers().values()) == {None}  # one fault is tried again


def test_when_the_time_is_over_nothing_is_started(world):
    world.take_down(names="maker", maker=GONE)
    head = world.head()
    assert world.right(seconds=0).trouble == {"no_time"} and world.head() == head


# T4: the way in


def way_in(monkeypatch, capsys, world, *argv, **env):
    monkeypatch.setattr(entry, "ROOT", world.work)
    monkeypatch.setattr(entry, "open_store", lambda: world.store)
    monkeypatch.setattr(entry.parts, "FirestoreStore", lambda store, name: Bytes())
    code = entry.main(list(argv))
    shown = capsys.readouterr()
    assert shown.err == ""
    return code, shown.out


@pytest.mark.parametrize("switch", [None, "0", "1"])
def test_a_take_down_is_answered_whatever_the_two_switches_say(monkeypatch, capsys, world, switch):
    for name in ("ZEITGEIST_SOUNDTRACK", "ZEITGEIST_LISTEN_PAGE"):
        monkeypatch.delenv(name, raising=False) if switch is None else monkeypatch.setenv(name, switch)
    world.take_down(maker=GONE, date=NIGHTS[2])
    assert way_in(monkeypatch, capsys, world) == (0, "music_public=main_clean silenced=1 added=0 unclear=1\n")
    assert world.makers() == {NIGHTS[0]: GONE, NIGHTS[1]: GONE, NIGHTS[2]: None}


def test_trouble_gives_exit_1_and_no_text_of_the_store(monkeypatch, capsys, world):
    world.store.load_run_records = lambda **_: (_ for _ in ()).throw(RuntimeError("private text"))
    assert way_in(monkeypatch, capsys, world) == (1, "music_public=trouble:take_downs_unread silenced=0 added=0 unclear=0\n")
    assert way_in(monkeypatch, capsys, world, "--first-count") == (1, "music_public=trouble:take_downs_unread silenced=0 added=0 unclear=0\n")
    for error in (RuntimeError, SystemExit):
        monkeypatch.setattr(entry, "open_store", lambda: (_ for _ in ()).throw(error("private text")))
        assert entry.main([]) == 1 and capsys.readouterr().out == "music_public=trouble:error silenced=0 added=0 unclear=0\n"


# The owner's notice of an entry that nobody can read, which stops all new music until a person mends it.


def unread_entry(world, name="withdrawn:by-request-7"):
    world.store.save_run_record(name, {"run_id": name, "kind": "of_a_new_kind"})


def starts(monkeypatch, capsys, world, sent=True):
    """Start the step as a night does, and say which notices went out in that start."""
    notices = []
    monkeypatch.setattr(entry.owner_alert, "notify", lambda **what: notices.append(what) or sent)
    shown = way_in(monkeypatch, capsys, world)
    return shown, notices


NOTICE = {"stage": "music", "code": "take-down-unread"}


def test_the_owner_hears_once_of_each_entry_that_nobody_can_read_and_again_when_it_comes_back(monkeypatch, capsys, world):
    stopped = (1, "music_public=trouble:take_down_without_a_name silenced=0 added=0 unclear=0 stopped_by=unnamed\n")
    unread_entry(world)
    assert starts(monkeypatch, capsys, world) == (stopped, [NOTICE])
    assert starts(monkeypatch, capsys, world) == (stopped, [])
    world.take_down("b", names="photograph")  # of a known kind, and names nothing
    assert starts(monkeypatch, capsys, world) == (stopped, [NOTICE]) and starts(monkeypatch, capsys, world) == (stopped, [])
    assert withdrawn.undo(world.store, "withdrawn:by-request-7", by="the owner")
    assert starts(monkeypatch, capsys, world) == (stopped, [])
    assert withdrawn.undo(world.store, "withdrawn:b", by="the owner")
    clean = (0, "music_public=main_clean silenced=0 added=0 unclear=0\n")
    assert starts(monkeypatch, capsys, world) == (clean, []) and world.store.load_run_record(entry.TOLD_ID) is None
    world.store.save_run_record("withdrawn:by-request-7", {"run_id": "withdrawn:by-request-7", "kind": "of_another_new_kind"})
    assert starts(monkeypatch, capsys, world) == (stopped, [NOTICE])


def test_a_mended_entry_that_comes_back_while_another_one_stands_is_told_again(monkeypatch, capsys, world):
    unread_entry(world), unread_entry(world, "withdrawn:by-request-8")
    assert starts(monkeypatch, capsys, world)[1] == [NOTICE]
    assert withdrawn.undo(world.store, "withdrawn:by-request-8", by="the owner") and starts(monkeypatch, capsys, world)[1] == []
    world.store.save_run_record("withdrawn:by-request-8", {"run_id": "withdrawn:by-request-8", "kind": "of_another_new_kind"})
    assert starts(monkeypatch, capsys, world)[1] == [NOTICE] and starts(monkeypatch, capsys, world)[1] == []


def test_two_unreadable_entries_of_one_night_make_one_notice(monkeypatch, capsys, world):
    unread_entry(world), unread_entry(world, "withdrawn:by-request-8")
    assert starts(monkeypatch, capsys, world)[1] == [NOTICE] and starts(monkeypatch, capsys, world)[1] == []


def test_the_notice_and_its_mark_hold_no_name_and_the_mark_is_no_take_down(monkeypatch, capsys, world):
    unread_entry(world, "withdrawn:some-person")
    assert starts(monkeypatch, capsys, world)[1] == [NOTICE]
    assert "person" not in json.dumps(world.store.load_run_record(entry.TOLD_ID))
    assert withdrawn.checked(world.store).unread == {"withdrawn:some-person"}


def nameless_for_once(monkeypatch, world, name="withdrawn:by-request-7"):
    load = world.store.load_run_record
    monkeypatch.setattr(world.store, "load_run_record", lambda key: (_ for _ in ()).throw(TimeoutError()) if key == name else load(key))


@pytest.mark.parametrize("failing,notices", [(1, [1, 0, 0, 0]), (0, [1, 1, 0, 0])], ids=["after it was told", "on its first night"])
def test_a_name_that_the_store_does_not_give_for_one_night_brings_one_more_notice_at_most(monkeypatch, capsys, world, failing, notices):
    unread_entry(world)
    counts = []
    for night in range(4):
        with monkeypatch.context() as busy:
            if night == failing:
                nameless_for_once(busy, world)
            counts.append(len(starts(busy, capsys, world)[1]))
    assert counts == notices


def test_an_entry_without_a_name_is_told_once_and_a_new_one_beside_it_when_it_is_mended(monkeypatch, capsys, world):
    world.store.save_run_record("withdrawn:by-hand", {"kind": "of_a_new_kind"})
    assert starts(monkeypatch, capsys, world)[1] == [NOTICE] and starts(monkeypatch, capsys, world)[1] == []
    unread_entry(world)
    assert starts(monkeypatch, capsys, world)[1] == []
    world.store.delete_run_record("withdrawn:by-hand")
    assert starts(monkeypatch, capsys, world)[1] == [NOTICE] and starts(monkeypatch, capsys, world)[1] == []


def test_a_list_that_can_be_read_costs_no_notice_and_no_mark(monkeypatch, capsys, world):
    world.take_down(names="maker", maker=GONE)
    assert starts(monkeypatch, capsys, world)[1] == [] and world.store.load_run_record(entry.TOLD_ID) is None


def test_a_notice_that_does_not_go_out_is_tried_again_the_next_night(monkeypatch, capsys, world):
    unread_entry(world)
    for _ in range(3):
        assert starts(monkeypatch, capsys, world, sent=False)[1] == [NOTICE]
    assert starts(monkeypatch, capsys, world)[1] == [NOTICE] and starts(monkeypatch, capsys, world)[1] == []


@pytest.mark.parametrize("kept,notices", [(0, [0, 1, 0]), (1, [1, 1, 0])], ids=["cut at the first mark", "cut at the second mark"])
def test_a_start_that_is_cut_around_the_notice_loses_none_and_sends_two_at_most(monkeypatch, capsys, world, kept, notices):
    unread_entry(world)
    save, left = world.store.save_run_record, [kept]

    def cut(name, record):
        if name == entry.TOLD_ID:
            if not left[0]:
                raise TimeoutError
            left[0] -= 1
        save(name, record)

    with monkeypatch.context() as first:
        first.setattr(world.store, "save_run_record", cut)
        counts = [len(starts(first, capsys, world)[1])]
    assert counts + [len(starts(monkeypatch, capsys, world)[1]) for _ in range(2)] == notices


def test_a_list_that_cannot_be_read_for_one_night_does_not_bring_the_notice_again(monkeypatch, capsys, world):
    unread_entry(world)
    assert starts(monkeypatch, capsys, world)[1] == [NOTICE]
    with monkeypatch.context() as busy:
        busy.setattr(world.store, "load_run_records", lambda **_: (_ for _ in ()).throw(RuntimeError("private text")))
        assert "trouble:take_downs_unread" in starts(busy, capsys, world)[0][1]
    assert starts(monkeypatch, capsys, world)[1] == []


def test_a_notice_that_hangs_or_breaks_changes_neither_the_line_nor_the_exit_code(monkeypatch, capsys, world):
    unread_entry(world)
    expected, never = starts(monkeypatch, capsys, world, sent=False)[0], threading.Event()
    monkeypatch.setattr(entry, "NOTICE_SECONDS", 0.05)
    monkeypatch.setattr(entry.owner_alert, "notify", lambda **what: never.wait(20))
    assert way_in(monkeypatch, capsys, world) == expected
    never.set()
    monkeypatch.setattr(entry, "tell_owner", lambda *what: (_ for _ in ()).throw(RuntimeError("private text")))
    assert way_in(monkeypatch, capsys, world) == expected


def test_the_notice_of_an_unreadable_take_down_has_fixed_words_that_say_how_to_mend_it():
    from src.zeitgeist import owner_reasons

    code, reason = owner_reasons.resolve(**NOTICE)
    assert code == NOTICE["code"] and reason.cls == "owner-act" and "stopped_by" in reason.fix and "Do not delete it" in reason.fix


# The owner's notice of a list that could not be trusted on three evenings: it stops new music too, and every answer to a take-down.
LIST_NOTICE = {"stage": "music", "code": "take-down-list-untrusted"}
GOOD, LOST = public_state.Report(), public_state.Report(trouble={"take_downs_missing"})


def evenings(monkeypatch, store, *reports, sent=True):
    """One start on each of these evenings, None for an evening without one; the numbers of the evenings with a notice."""
    told, day = [], [0]
    monkeypatch.setattr(entry.owner_alert, "notify", lambda **what: told.append(day[0]) or what != LIST_NOTICE or sent)
    for day[0], report in enumerate(reports, 1):
        if report:
            entry.tell_owner_of_the_list(store, report, f"2026-12-{day[0]:02d}")
    return told


@pytest.mark.parametrize("reports,told", [
    ([GOOD, LOST, LOST, LOST, LOST, LOST], [4]), ([GOOD, LOST, LOST, GOOD, LOST, LOST], []), ([GOOD, LOST, None, LOST, LOST], [5]),
    ([GOOD, LOST, LOST, LOST, GOOD, LOST, LOST, LOST], [4, 8]), ([LOST] * 5, []),
    ([GOOD, LOST, LOST, public_state.Report(trouble={"error"}), LOST], [5]),
    ([GOOD, LOST, LOST, public_state.Report(trouble={"take_down_without_a_name"}, stopped_by={"withdrawn:a"}), LOST], []),
], ids=["once", "a good one between", "an evening without a start", "again after it was good", "never counted yet", "not known if read",
        "read with an entry that nobody can read"])
def test_the_owner_hears_once_when_the_list_was_not_to_be_trusted_on_three_evenings(monkeypatch, reports, told):
    assert evenings(monkeypatch, InMemoryStateStore(), *reports) == told


@pytest.mark.parametrize("word,counts", [("take_downs_missing", True), ("take_downs_not_counted", True), ("take_downs_unread", True), ("push_failed", False)])
def test_only_trouble_with_the_list_itself_counts(monkeypatch, word, counts):
    assert evenings(monkeypatch, InMemoryStateStore(), GOOD, *[public_state.Report(trouble={word})] * 3) == [4] * counts


def test_three_starts_of_one_evening_are_one_evening(monkeypatch):
    store = InMemoryStateStore()
    assert evenings(monkeypatch, store, GOOD, LOST) == []
    for _ in range(3):
        entry.tell_owner_of_the_list(store, LOST, "2026-12-02")
    assert store.load_run_record(entry.LIST_ID)["evenings"] == ["2026-12-02"]


def test_the_notice_of_the_list_is_tried_again_until_it_goes_out(monkeypatch):
    store = InMemoryStateStore()
    assert evenings(monkeypatch, store, GOOD, LOST, LOST, LOST, LOST, sent=False) == [4, 5]
    assert evenings(monkeypatch, store, None, None, None, None, None, LOST, LOST) == [6]


def test_a_start_notes_the_evening_on_which_the_list_was_not_to_be_trusted(monkeypatch, capsys, world):
    assert starts(monkeypatch, capsys, world)[1] == [] and world.store.load_run_record(entry.LIST_ID)["evenings"] == []
    monkeypatch.setattr(world.store, "load_run_records", lambda **_: [])
    assert "trouble:take_downs_missing" in starts(monkeypatch, capsys, world)[0][1]
    assert len(world.store.load_run_record(entry.LIST_ID)["evenings"]) == 1


def test_a_spoilt_mark_of_the_entries_does_not_silence_the_notice_of_the_list(monkeypatch, capsys, world):
    world.store.save_run_record(entry.TOLD_ID, {"run_id": entry.TOLD_ID, "kind": entry.TOLD_KIND, "told": None, "tried": []})
    expected = way_in(monkeypatch, capsys, world)
    assert expected[0] == 0 and world.store.load_run_record(entry.LIST_ID)["evenings"] == []
    assert world.store.load_run_record(entry.TOLD_ID)["told"] is None  # the first one did break


def test_the_notice_of_the_list_has_fixed_words_of_its_own():
    from src.zeitgeist import owner_reasons

    code, reason = owner_reasons.resolve(**LIST_NOTICE)
    assert code == LIST_NOTICE["code"] and reason.cls == "owner-act" and all(word in reason.fix for word in entry.UNTRUSTED)


def test_the_first_count_is_stored_once(monkeypatch, capsys, world):
    world.store.delete_run_record(withdrawn.COUNT_ID)
    with pytest.raises(withdrawn.Unsure):
        world.take_down(names="maker", maker=GONE)
    assert way_in(monkeypatch, capsys, world)[0] == 1
    assert way_in(monkeypatch, capsys, world, "--first-count") == (0, "take_downs=counted count=1\n")
    assert way_in(monkeypatch, capsys, world, "--first-count") == (1, "take_downs=counted_before\n")
    assert way_in(monkeypatch, capsys, world)[0] == 0


def test_a_store_that_is_not_the_shared_one_is_refused(monkeypatch, capsys):
    monkeypatch.setattr("src.state_store.get_state_store", lambda repo_root: InMemoryStateStore())
    assert entry.main([]) == 1 and "trouble:wrong_store" in capsys.readouterr().out


def test_the_way_in_loads_no_model_no_choice_and_no_music_service():
    # The edition's package loads its own modules, the spend guard among them, whoever asks for a part of it; no client is made.
    code = ("import sys; sys.path.insert(0, '.')\nfrom scripts import make_music_right\nimport src.state_store\n"
            "print([name for name in sys.modules if name.startswith(('google.genai', 'fastembed', 'src.sound.choice', 'src.sound.limits', "
            "'scripts.choose_music', 'src.sound.jamendo'))])")
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
    assert done.stdout.strip() == "[]", done.stdout + done.stderr


# A2, A4, and an older night whose music was lost: the additions on real git. What a night itself gives is in test_sound_join_wiring.py.


def real_page(night, number, silent=False):
    """A whole page of a night that passes the page's own checks, and the result that its night stored."""
    made = listen_records.night("S1_PLATE", night)
    url = f"https://www.jamendo.com/track/{number}"
    piece = {**made["piece"], "date": night, "url": url}
    sound = {"schema_version": 1, "date": night, "url": url, "stream_url": f"https://prod-1.storage.jamendo.com/?trackid={number}&format=mp32",
             "seconds": 223, "loudness": [50] * 120}
    music = {"piece": None, "recording": None} if silent else {"piece": piece, "recording": handover.page_sound(sound)}
    return {**made, **music}, {"kind": "soundtrack", "date": night, "reason": "chosen", "piece": piece, "recording": sound}


def with_lost_music(world, lost):
    """The newest night is public and right; so many older nights are silent though their stored result is a piece."""
    nights = [f"2026-12-{day}" for day in range(10, 10 + lost)]
    newest, result = real_page(NIGHTS[2], 99)
    files = {f"{FOLDER}/{NIGHTS[2]}.json": newest, PIECE_FILES[0]: result["piece"], PIECE_FILES[1]: result["recording"],
             "data/pulse_feed.json": json.dumps({"entries": [listen_records.feed_entry(listen_records.night("S1_PLATE", NIGHTS[2]))]})}
    world.store.save_run_record(f"soundtrack:{NIGHTS[2]}", result)
    for number, night in enumerate(nights, 100):
        page_, result = real_page(night, number, silent=True)
        files[f"{FOLDER}/{night}.json"] = page_
        world.store.save_run_record(f"soundtrack:{night}", result)
    world.put(files)
    return nights


def test_an_older_night_that_lost_its_music_gets_it_back_in_the_same_page(world):
    nights = with_lost_music(world, 3)
    world.take_down(names="track", track="https://www.jamendo.com/track/101")
    assert world.right(music=True, pages=True).added == {nights[0], nights[2]}
    assert world.show(nights[0]) == json.loads(json.dumps(real_page(nights[0], 100)[0])) and world.show(nights[1])["piece"] is None
    head = world.head()
    assert not world.right(music=True, pages=True).trouble and world.head() == head


def test_an_undone_take_down_silences_nothing_and_the_music_comes_back_where_the_night_s_result_still_has_it(world):
    nights = with_lost_music(world, 2)
    world.take_down(names="track", track="https://www.jamendo.com/track/99")
    world.take_down("b", names="track", track="https://www.jamendo.com/track/100")
    assert world.right(music=True, pages=True).silenced == {NIGHTS[2]} and world.show(nights[0])["piece"] is None
    for key in ("withdrawn:a", "withdrawn:b"):
        assert withdrawn.undo(world.store, key, by="the owner")
    world.store.save_run_record(f"soundtrack:{nights[0]}", {"kind": "soundtrack", "date": nights[0], "reason": "chosen"})  # cleaned: no piece is left
    report = world.right(music=True, pages=True)
    assert not report.trouble and not report.silenced and report.added == {NIGHTS[2]}
    assert set(PIECE_FILES) <= world.paths() and world.show(nights[0])["piece"] is None and world.show(nights[1])["piece"]


def test_more_than_three_nights_to_add_stops_the_additions_and_not_the_take_downs(world):
    nights = with_lost_music(world, 4)
    world.take_down(names="track", track="https://www.jamendo.com/track/99")
    report = world.right(music=True, pages=True)
    assert report.trouble == {"too_many_additions"} and not report.added and not report.current and report.silenced == {NIGHTS[2]}
    assert all(world.show(night)["piece"] is None for night in (*nights, NIGHTS[2]))


def test_the_two_record_files_follow_the_newest_night_of_the_public_feed_and_an_older_page_keeps_its_music(world):
    with_lost_music(world, 0)
    entries = [listen_records.feed_entry(listen_records.night("S1_PLATE", night)) for night in (NIGHTS[2], "2026-12-20")]
    world.put({"data/pulse_feed.json": json.dumps({"entries": entries})})
    assert world.right(music=False, pages=False).line().startswith("music_public=main_clean") and set(PIECE_FILES) <= world.paths()
    report = world.right(music=True, pages=True)
    assert report.line() == "music_public=main_clean silenced=0 added=0 unclear=0 page=no_half left=result_not_known" and set(PIECE_FILES) <= world.paths()
    world.store.save_run_record("soundtrack:2026-12-20", {"kind": "soundtrack", "date": "2026-12-20", "reason": "none_fits"})
    assert world.right(music=True, pages=True).line() == "music_public=main_clean silenced=0 added=0 unclear=0 page=no_half"
    assert not set(PIECE_FILES) & world.paths() and world.show(NIGHTS[2])["piece"]


@pytest.mark.parametrize("feed", [None, "{", '{"entries": []}'])
def test_without_a_feed_that_can_be_read_nothing_is_added_or_cleared_and_take_downs_are_still_answered(world, feed):
    with_lost_music(world, 2)
    world.put({"data/pulse_feed.json": feed})
    world.take_down(names="track", track="https://www.jamendo.com/track/1")
    assert world.right(music=True, pages=True).trouble == {"no_feed"}
    assert world.show(NIGHTS[0])["piece"] is None and set(PIECE_FILES) <= world.paths()


def test_stored_results_that_cannot_be_read_add_nothing_and_hold_up_no_take_down(world):
    with_lost_music(world, 1)
    world.take_down(names="track", track="https://www.jamendo.com/track/1")
    read, reads = world.store.load_run_records, []
    world.store.load_run_records = lambda **how: read(**how) if not reads.append(1) and len(reads) == 1 else (_ for _ in ()).throw(RuntimeError("private text"))
    assert world.right(music=True, pages=True).trouble == {"results_unread", "take_downs_unread"} and world.show(NIGHTS[0])["piece"] is None


@pytest.mark.parametrize("lost,word", [(None, "half_a_piece"), ("{", "file_unreadable,half_a_piece")])
@pytest.mark.parametrize("missing", [0, 1])
def test_half_a_piece_of_tonight_is_left_and_named_as_trouble_and_is_replaced_by_a_stored_result(world, missing, lost, word):
    with_lost_music(world, 0)
    kept = PIECE_FILES[1 - missing]
    result = world.store.load_run_record(f"soundtrack:{NIGHTS[2]}")
    world.store.delete_run_record(f"soundtrack:{NIGHTS[2]}")
    world.put({PIECE_FILES[missing]: lost, f"{FOLDER}/{NIGHTS[2]}.json": real_page(NIGHTS[2], 99, silent=True)[0]})
    before = git(world.bare, "show", f"main:{kept}")
    assert world.right(music=True).line() == f"music_public=trouble:{word} silenced=0 added=0 unclear=0"
    assert git(world.bare, "show", f"main:{kept}") == before
    world.store.save_run_record(f"soundtrack:{NIGHTS[2]}", result)
    world.right(music=True)
    assert set(PIECE_FILES) <= world.paths() and world.right(music=True).current


def test_a_short_list_of_results_is_trouble_and_takes_the_files_of_no_night(world):
    with_lost_music(world, 0)
    world.put({**world.record_files(NIGHTS[1], STAYS, track=7), f"{FOLDER}/{NIGHTS[2]}.json": real_page(NIGHTS[2], 99, silent=True)[0]})
    read, reads = world.store.load_run_records, []
    world.store.load_run_records = lambda **how: reads.append(1) or ([] if len(reads) == 2 else read(**how))
    head, report = world.head(), world.right(music=True)
    assert report.trouble == {"results_unread"} and not report.current and world.head() == head


def test_a_take_down_that_comes_while_the_answer_to_the_music_s_push_is_lost_is_answered_by_the_same_start(world):
    with_lost_music(world, 1)
    seen = []

    def gone(command, **kwargs):
        done = subprocess.run(command, **kwargs)
        if command[1] == "push":
            world.take_down(names="night", date="2026-12-10")
            seen.append("push")
        elif seen and command[1] == "fetch" and len(seen) <= public_state.ATTEMPTS:
            seen.append("fetch")
            return subprocess.CompletedProcess(command, 1, b"", b"private text")
        return done

    report = world.right(music=True, pages=True, run=gone)
    assert report.trouble == {"git"} and not report.current and report.silenced == {"2026-12-10"} and world.show("2026-12-10")["piece"] is None


def test_a_cleaning_that_hangs_is_left_behind_and_is_trouble(world, monkeypatch):
    over = threading.Event()
    monkeypatch.setattr(public_state, "CLEAN_SECONDS", 0.2)
    report = world.right(clean=lambda taken: over.wait(30))
    over.set()
    assert report.trouble == {"private_record"} and report.cleaned == 0


def test_the_step_takes_no_more_time_than_it_is_given(world):
    clock = [0.0]

    def late(command, **kwargs):
        clock[0] += kwargs["timeout"]
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    world.take_down(names="maker", maker=GONE)
    assert world.right(music=True, pages=True, run=late, clock=lambda: clock[0], seconds=100).trouble and clock[0] <= 100


@pytest.mark.parametrize("seconds", [40, 150, 1000])
def test_a_push_that_hangs_gets_no_more_than_its_own_limit_and_what_is_left_and_the_next_start_ends_it(world, seconds):
    clock, given = [0.0], []

    def hangs(command, **kwargs):
        if command[1] != "push":
            return subprocess.run(command, **kwargs)
        given.append((kwargs["timeout"], seconds - clock[0]))
        clock[0] += kwargs["timeout"]
        raise subprocess.TimeoutExpired(command, kwargs["timeout"], b"", b"private text")

    world.take_down(names="maker", maker=GONE)
    head = world.head()
    report = world.right(run=hangs, clock=lambda: clock[0], seconds=seconds)
    assert report.trouble == {"no_time" if seconds < 1000 else "push_failed"} and not report.silenced and world.head() == head
    assert all(limit == min(left, public_state.GIT_SECONDS) for limit, left in given) and clock[0] <= seconds and len(given) <= public_state.ATTEMPTS
    assert not world.right().trouble and set(world.makers().values()) == {None}


@pytest.mark.parametrize("fault", ["hangs", "raises"])
def test_a_page_part_that_hangs_or_breaks_costs_the_page_only_and_the_piece_goes_out(world, monkeypatch, fault):
    with_lost_music(world, 1)
    world.put({path: None for path in PIECE_FILES})
    over, asked = threading.Event(), []

    def join(*args):
        asked.append(args)
        if fault == "raises":
            raise SystemExit("private text")
        over.wait(30)

    monkeypatch.setattr(public_state, "PAGE_SECONDS", 0.2)
    monkeypatch.setattr(handover, "join", join)
    report = world.right(music=True, pages=True)
    over.set()
    assert report.line() == f"music_public=main_clean silenced=0 added=2 unclear=0 page={'timeout' if fault == 'hangs' else 'not_written'}"
    assert report.current and set(PIECE_FILES) <= world.paths() and world.show("2026-12-10")["piece"]
    assert len(asked) == (1 if fault == "hangs" else 2)  # once for the plan and once for the proof, but what hangs is asked once


def test_while_a_take_down_names_nothing_no_music_goes_out_although_the_others_are_answered(world):
    nights = with_lost_music(world, 1)
    world.take_down(names="photograph")
    world.take_down("b", names="night", date=NIGHTS[0])
    report = world.right(music=True, pages=True)
    assert report.trouble == {"take_down_without_a_name"} and not report.added and not report.current
    assert world.show(nights[0])["piece"] is None and world.show(NIGHTS[0])["piece"] is None


@pytest.mark.parametrize("readable", [True, False], ids=["nothing to push", "results that cannot be read"])
def test_a_take_down_that_comes_while_nothing_goes_out_is_answered_by_the_same_start(world, readable):
    with_lost_music(world, 0)
    read, seen = world.store.load_run_records, []

    def results(**how):
        seen.append(how)
        listed = read(**how)
        if len(seen) == 2:  # the list of take-downs was read before
            world.take_down(names="night", date=NIGHTS[2])
            if not readable:
                raise RuntimeError("private text")
        return listed

    world.store.load_run_records = results
    report = world.right(music=True, pages=True)
    assert report.trouble == (set() if readable else {"results_unread"}) and not report.added
    assert world.show(NIGHTS[2])["piece"] is None and not set(PIECE_FILES) & world.paths()


def no_push_of_the_music(command, **kwargs):
    """git as it is, but a push that carries the night's music never arrives. The take-downs have a push of their own."""
    if command[1] == "push":
        made = command[-1].split(":")[0]
        told = subprocess.run(["git", "log", "-1", "--format=%s", made], cwd=kwargs["cwd"], capture_output=True, text=True).stdout
        if told.startswith("Put the night's music"):
            return subprocess.CompletedProcess(command, 1, b"", b"refused")
    return subprocess.run(command, **kwargs)


@pytest.mark.parametrize("named", [True, False])
def test_after_a_lost_push_of_the_music_the_record_files_lose_an_earlier_piece_only_when_a_take_down_names_it(world, named):
    with_lost_music(world, 0)
    page_, result = real_page(NIGHTS[2], 99, silent=True)
    earlier = world.record_files(NIGHTS[1], GONE if named else STAYS, track=7)
    world.put({f"{FOLDER}/{NIGHTS[2]}.json": page_, **earlier})
    world.take_down(names="maker", maker=GONE)
    report = world.right(music=True, pages=True, run=no_push_of_the_music)
    assert "push_failed" in report.trouble and not report.current and not report.added and world.show(NIGHTS[2])["piece"] is None
    assert set(PIECE_FILES) <= world.paths() if not named else not set(PIECE_FILES) & world.paths()
    if not named:
        assert json.loads(git(world.bare, "show", f"main:{PIECE_FILES[0]}")) == json.loads(public_state.public_json(earlier[PIECE_FILES[0]]))
    assert world.right(music=True, pages=True).current
    assert json.loads(git(world.bare, "show", f"main:{PIECE_FILES[0]}")) == json.loads(public_state.public_json(result["piece"]))


# A take-down that comes while a start is running, at every point between two of its calls to git or to the store.

TONIGHT = NIGHTS[2]
TONIGHTS_PAGE = [f"{FOLDER}/{TONIGHT}{end}" for end in (".json", ".webp", "-dark.webp")]
# What is taken down, and whether tonight's page goes with it.
DURING = {"the page": ({"kind": "page_withdrawn", "date": TONIGHT}, True), "the page, and the tool dies": ({"kind": "page_withdrawn", "date": TONIGHT}, True),
          "the night": ({"names": "night", "date": TONIGHT}, False),
          "the maker": ({"names": "maker", "maker": STAYS}, False)}


@pytest.fixture(scope="module")
def night_to_put_right(first_world, tmp_path_factory):
    """Tonight's edition is out and its result is a piece, but a start died before its push: no page and no record files."""
    base = tmp_path_factory.mktemp("night")
    made = copied(first_world, base)
    root = listening_root(base, made.store)
    made.put({**{path: (root / path).read_bytes() for path in public_state.EDITION_FILES}, **dict.fromkeys(TONIGHTS_PAGE)})
    result = dict(zip(("piece", "recording"), build_files(TONIGHT, Edition("Lantern", "A light.", []), live("1000014", title="Harbour", maker=STAYS))))
    made.store.save_run_record(f"soundtrack:{TONIGHT}", {"kind": "soundtrack", "date": TONIGHT, "reason": "chosen", **result})
    return made


class EveryCall:
    """Counts the calls of a start to git and to the store, and lets the take-down act once, just before one of them."""

    def __init__(self, world, at, act):
        self.calls, self.at, self.act, self.store, self.last_look = 0, at, act, world.store, 0
        world.store = self

    def meet(self):
        self.calls += 1
        if self.calls == self.at:
            self.act()

    def __call__(self, command, **kwargs):
        self.meet()
        return subprocess.run(command, **kwargs)

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.meet()
            if name == "load_run_records":
                self.last_look = self.calls
            return getattr(self.store, name)(*args, **kwargs)
        return call


def tool_acts(world, store, what):
    """The take-down tool: its entry first, then a commit that takes away what is there; none when there is nothing."""
    told, whole = DURING[what]
    withdrawn.take_down(store, f"withdrawn:{TONIGHT}", {"kind": "music_withdrawn", "track": None, "maker": None, **told})
    if what.endswith("dies"):
        return
    there = world.paths()
    edits = dict.fromkeys(path for path in (*PIECE_FILES, *(TONIGHTS_PAGE if whole else ())) if path in there)
    if not whole and TONIGHTS_PAGE[0] in there:
        edits[TONIGHTS_PAGE[0]] = {**world.show(TONIGHT), "piece": None, "recording": None}
    if edits:
        world.put(edits)


def left_over(world, what):
    """Where the music that was taken down still stands in public, and the page when that went too."""
    there = world.paths()
    found = [path for path in PIECE_FILES if path in there]
    if TONIGHTS_PAGE[0] in there and (DURING[what][1] or world.show(TONIGHT)["piece"]):
        found.append("the page")
    return found


@pytest.mark.parametrize("what", DURING)
@pytest.mark.parametrize("pages", [True, False])
def test_a_take_down_at_any_point_of_a_running_start_wins_and_no_later_start_brings_anything_back(what, pages, night_to_put_right, tmp_path):
    def run(at):
        base = tmp_path / str(at)
        base.mkdir()
        world = copied(night_to_put_right, base)
        store = world.store
        calls = EveryCall(world, at, lambda: tool_acts(world, store, what))
        report = world.right(music=True, pages=pages, run=calls)
        if at > calls.calls:
            tool_acts(world, store, what)
        world.store = store
        if at == 10 ** 6:
            return calls.calls, calls.last_look
        # After the start's last look only the tool itself, or the next start, can take the files away.
        after = [] if what.endswith("dies") and at > calls.last_look else left_over(world, what)
        later = world.right(music=True, pages=pages)
        end = calls.calls, report.line(), after, left_over(world, what), later.trouble
        shutil.rmtree(base, ignore_errors=True)
        return end
    total, last_look = run(10 ** 6)
    with ThreadPoolExecutor(4) as pool:
        ends = dict(zip(range(1, total + 2), pool.map(run, range(1, total + 2))))
    assert last_look > 20 and not {at: end for at, end in ends.items() if end[2] or end[3] or end[4]}


@pytest.mark.parametrize("pages", [True, False])
@pytest.mark.parametrize("what", ["the page", "the night", "the maker"])
def test_a_piece_that_is_named_while_a_start_makes_its_commit_never_reaches_the_remote(what, pages, night_to_put_right, tmp_path):
    world = copied(night_to_put_right, tmp_path)
    report = world.right(music=True, pages=pages, run=Runner("commit-tree", lambda: tool_acts(world, world.store, what)))
    assert not report.trouble and STAYS not in git(world.bare, "log", "-p", "main")


@pytest.mark.parametrize("pages", [True, False])
def test_the_two_record_files_of_a_page_that_was_taken_down_go_at_any_later_start(pages, night_to_put_right, tmp_path):
    world = copied(night_to_put_right, tmp_path)
    read = world.store.load_run_records

    def taken_down_and_the_store_fails():
        tool_acts(world, world.store, "the page, and the tool dies")
        world.store.load_run_records = lambda **_: (_ for _ in ()).throw(RuntimeError("private text"))

    def run(command, **kwargs):
        done = subprocess.run(command, **kwargs)
        if command[1] == "push":
            taken_down_and_the_store_fails()
        return done

    assert world.right(music=True, pages=pages, run=run).trouble == {"take_downs_unread"} and set(PIECE_FILES) <= world.paths()
    world.store.load_run_records = read
    for music in (False, True):  # the first is the step that only answers take-downs
        assert not world.right(music=music, pages=music and pages).trouble and left_over(world, "the page") == []
    world.put(world.record_files(NIGHTS[1]))  # those of another night stay
    assert not world.right().trouble and set(PIECE_FILES) <= world.paths()
