"""Whose night it is: Google's parts or GitHub's page job. The two are played against each other with a clock of our own, so their steps meet in every order."""
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import subprocess
import sys
import threading
import time

import pytest

from scripts import night_turn
from scripts.night_turn import ALONE, AT_WORK, DEAD, EVERY, QUIET, Google, look
from src.state_store import InMemoryStateStore

DAY = "2030-01-02"
TAKEN = {"google": "", "taken": DAY}
SIGN, NOTE = f"night_parts:{DAY}", f"night_taken:{DAY}"


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now

    def nap(self, seconds):
        self.now += seconds


def refuse(*words):
    raise OSError


def silent(store, *names):
    """The same store, which doesn't answer these questions."""
    for name in names or ("load_run_record", "save_run_record", "create_run_record"):
        setattr(store, name, refuse)
    return store


def part(store, clock, name="music"):
    return Google(store, DAY, name, clock, clock.nap)


def asked(store, clock):
    return look(store, DAY, clock, clock.nap)


def test_a_night_that_google_never_started_is_githubs_after_five_minutes():
    store, clock = InMemoryStateStore(), Clock()
    began = clock()
    assert asked(store, clock) == TAKEN and store.load_run_record(NOTE) and clock() - began == night_turn.HANDING_OVER
    assert not part(store, clock).begin()   # and a part that comes late does nothing


def test_a_part_at_work_keeps_the_night_and_github_writes_nothing():
    store, clock = InMemoryStateStore(), Clock()
    assert part(store, clock).begin()
    clock.nap(DEAD - 1)
    assert asked(store, clock) == AT_WORK and store.load_run_record(NOTE) is None


def test_a_start_between_the_edition_and_its_first_sign_leaves_the_night_to_google():
    store, clock = InMemoryStateStore(), Clock()

    def nap(seconds):
        clock.nap(seconds)
        part(store, clock, "edition").sign()
    assert look(store, DAY, clock, nap) == AT_WORK and store.load_run_record(NOTE) is None


@pytest.mark.parametrize("result, said", [("green", AT_WORK), ("recovered", AT_WORK), ("blocked", AT_WORK), ("red after an upload", AT_WORK), ("red", TAKEN), ("held", TAKEN), ("waiting", TAKEN)])
@pytest.mark.parametrize("taken", [False, True])
def test_a_night_whose_page_had_its_upload_is_left_alone_and_one_without_a_page_is_taken(result, said, taken):
    store, clock = InMemoryStateStore(), Clock()
    part(store, clock).begin()
    if taken:
        store.create_run_record(NOTE, {})
    store.save_run_record(f"site_publish:{DAY}", {"result": result.split()[0], "uploaded": "upload" in result})
    clock.nap(DEAD)
    assert asked(store, clock) == said


def test_a_part_that_was_killed_loses_the_night_for_good():
    store, clock = InMemoryStateStore(), Clock()
    assert part(store, clock).begin()
    clock.nap(DEAD)
    assert asked(store, clock) == TAKEN
    clock.nap(3600)
    assert asked(store, clock) == TAKEN   # GitHub's next start finds its own note and goes on


def test_a_part_that_broke_off_is_found_after_the_link_that_came_after_it_has_ended():
    store, clock = InMemoryStateStore(), Clock()
    page, link = part(store, clock, "page"), part(store, clock, "link")
    assert page.begin()
    clock.nap(QUIET)   # the store was silent for the page, and it stopped in its upload
    assert page.lost() and link.begin()
    link.end()
    clock.nap(DEAD)
    assert asked(store, clock) == TAKEN


def test_github_waits_until_a_part_that_may_still_be_at_work_has_stopped():
    store, clock = InMemoryStateStore(), Clock()
    page = part(store, clock, "page")
    assert page.begin()
    store.create_run_record(NOTE, {})
    began = clock()
    assert asked(store, clock) == TAKEN and clock() - began > QUIET and page.lost()


@pytest.mark.parametrize("fails", ["save_run_record", "load_run_record", ""])
def test_a_part_that_cannot_write_or_cannot_look_stops_before_github_calls_it_dead(fails):
    store, clock = InMemoryStateStore(), Clock()
    music, began = part(store, clock), clock()
    assert music.begin()
    silent(store, *[fails] if fails else [])
    while not music.lost() and clock() - began < DEAD:
        clock.nap(EVERY)
        music.beat()
    assert QUIET <= clock() - began < DEAD - 2 * EVERY
    assert not part(store, clock).begin()


def test_a_sign_that_hangs_does_not_hide_that_the_part_has_to_stop():
    store, clock = InMemoryStateStore(), Clock()
    music = part(store, clock)
    assert music.begin() and not music.lost()
    clock.nap(QUIET)
    assert music.lost()   # no beat came back


def test_a_store_that_is_silent_for_some_minutes_puts_nobody_beside_a_part_at_work():
    store, clock = InMemoryStateStore(), Clock()
    assert part(store, clock).begin()
    answer, back = store.load_run_record, clock() + 300
    store.load_run_record = lambda name: answer(name) if clock() >= back else refuse()
    assert asked(store, clock) == AT_WORK


@pytest.mark.parametrize("fails", ["create_run_record", "load_run_record", ""])
def test_github_goes_on_alone_only_when_a_part_with_the_same_trouble_has_stopped(fails, capsys):
    store, clock = InMemoryStateStore(), Clock()
    began = clock()
    assert asked(silent(store, *[fails] if fails else []), clock) == ALONE and clock() - began >= QUIET
    assert "doesn't answer" in capsys.readouterr().out


class World:
    """One clock for several actors: the one whose time comes first acts, alone. Every question to the store takes a while, sometimes a long one."""

    def __init__(self, dice):
        self.dice, self.turn, self.wakes, self.now = dice, threading.Condition(), {}, 0.0

    def wait(self, me, seconds):
        with self.turn:
            self.wakes[me] = self.now + seconds
            self.turn.notify_all()
            self.turn.wait_for(lambda: len(self.wakes) == self.actors and min(self.wakes, key=lambda who: (self.wakes[who], who)) == me)
            self.now = self.wakes[me]

    def play(self, **actors):
        self.actors, threads = len(actors), []

        def act(name, work):
            try:
                self.wait(name, 0)
                work()
            except Exception as fault:
                self.fault = fault
            finally:
                with self.turn:
                    self.wakes.pop(name, None)
                    self.actors -= 1
                    self.turn.notify_all()
        self.fault = None
        for name, work in actors.items():
            threads.append(threading.Thread(target=act, args=(name, work), daemon=True))
            threads[-1].start()
        for thread in threads:
            thread.join(20)
            assert not thread.is_alive()
        if self.fault:
            raise self.fault


class Slow(InMemoryStateStore):
    def through(self, world, me):
        def delay():
            return world.dice.choice([world.dice.uniform(0.02, 0.4)] * 6 + [world.dice.uniform(1, 70)])

        def slowly(name):
            def ask(*words):
                world.wait(me, delay())
                found = getattr(self, name)(*words)
                world.wait(me, delay())   # so a write can be there long before its answer
                return found
            return ask
        return type("Asked", (), {name: staticmethod(slowly(name)) for name in ("load_run_record", "save_run_record", "create_run_record")})()


def meet(seed):
    """One night on which GitHub looks while Google's next part begins, after a gap that is just short of or just past what counts as dead."""
    dice = random.Random(seed)
    world, store, worked, left = World(dice), Slow(), [], []
    store.save_run_record(SIGN, {"part": "music", "at": -DEAD + dice.uniform(-60, 60)})

    def google():
        world.wait("google", dice.uniform(0, 6))
        page = Google(store.through(world, "google"), DAY, "page", lambda: world.now, lambda seconds: world.wait("google", seconds))
        if page.begin():
            began = world.now
            while world.now < began + 1800 and not page.lost():
                world.wait("google", EVERY)
                page.beat()
            worked.append(("google", began, world.now, not page.lost()))

    def github():
        for start in (dice.uniform(0, 2), 3600):
            world.wait("github", max(0, start - world.now))
            said = look(store.through(world, "github"), DAY, lambda: world.now, lambda seconds: world.wait("github", seconds))
            if said["google"]:
                left.append(world.now)
            elif not any(end for who, _, _, end in worked if who == "google"):
                worked.append(("github", world.now, world.now + 900, True))
                return
    world.play(google=google, github=github)
    return worked, bool(left)


def test_of_two_that_meet_in_the_same_seconds_exactly_one_makes_the_night():
    ends = {"google": 0, "github": 0}
    for seed in range(4000):
        worked, left = meet(seed)
        done = [who for who, _, _, end in worked if end]
        assert len(done) == 1 and not (left and done == ["github"]), (seed, worked)   # a night that GitHub left alone is made by Google, not an hour later
        ends[done[0]] += 1
        spans = sorted((began, ended) for _, began, ended, _ in worked)
        assert all(first[1] <= second[0] for first, second in zip(spans, spans[1:])), (seed, worked)
    assert min(ends.values()) > 400   # they did meet: each got the night on many of them


MORNING = datetime(2030, 1, 2, 9, 25, tzinfo=timezone.utc)


@pytest.fixture
def told(monkeypatch, tmp_path):
    def main(store, now=MORNING, editions=(DAY,)):
        clock, out = Clock(now.timestamp()), tmp_path / "out"
        out.unlink(missing_ok=True)
        (tmp_path / "data").mkdir(exist_ok=True)
        (tmp_path / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": day} for day in editions]}))
        monkeypatch.setattr(night_turn, "ROOT", tmp_path)
        monkeypatch.setattr(night_turn.look, "__defaults__", (clock, clock.nap, night_turn.STOPPED))
        monkeypatch.setenv("GITHUB_OUTPUT", str(out))
        assert night_turn.main(["look"], now, lambda: store) == 0
        return out.read_text()
    return main


def test_a_start_by_the_clock_gives_a_silent_store_up_after_a_minute(told, monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    store = silent(InMemoryStateStore())
    assert told(store) == "google=\ntaken=\n"
    assert night_turn.look.__defaults__[0].now - MORNING.timestamp() < 61


def test_the_page_job_is_told_who_makes_the_night(told):
    store = InMemoryStateStore()
    part(store, Clock(MORNING.timestamp() - 60)).begin()
    assert told(store) == "google=at_work\ntaken=\n"
    assert told(InMemoryStateStore()) == f"google=\ntaken={DAY}\n"
    assert night_turn.main(["take"]) == 2


def test_a_start_before_the_edition_leaves_the_night_to_whoever_makes_it(told):
    """Any green run of the daily workflow starts the page job, also one at half past midnight."""
    store, early = InMemoryStateStore(), MORNING.replace(hour=5)
    assert told(store, early, ["2030-01-01"]) == "google=at_work\ntaken=\n" and store.load_run_record(NOTE) is None
    assert part(store, Clock(early.timestamp() + 14_000)).begin()
    assert told(InMemoryStateStore(), MORNING.replace(hour=13), ["2030-01-01"]) == "google=\ntaken=\n"   # the page job then says that the edition is missing


def test_the_store_of_the_parts_is_the_one_the_nights_switches_name():
    store = night_turn.store_of({"FIRESTORE_COLLECTION_PREFIX": "p_", "FIRESTORE_DATABASE_ID": "other"})
    assert (store.collection_prefix, store._database_id, store._project_id, store.canonical_only) == ("p_", "other", "git-readme-features", True)
    assert night_turn.store_of({})._database_id == "(default)"


def test_a_part_gives_signs_until_it_ends(monkeypatch):
    monkeypatch.setattr(night_turn, "EVERY", 0.01)
    store, signs = InMemoryStateStore(), []
    one = Google(store, DAY, "music", nap=lambda seconds: None)
    assert one.begin()
    store.save_run_record = lambda name, record: signs.append(record)
    one.keep_on()
    time.sleep(0.3)
    one.end()
    time.sleep(0.1)
    given = len(signs)
    time.sleep(0.1)
    assert given > 2 and len(signs) == given


@pytest.mark.parametrize("line, on", [("START_PARTS = False", ""), ("START_PARTS = True", "true"), ("START_PARTS = True   # yes", "true"), ("# START_PARTS = True", "")])
def test_the_page_job_reads_the_switch_without_a_package(tmp_path, line, on):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/cloud_night.py").write_text(f"import httpx\n{line}\n")
    (tmp_path / "scripts/night_turn.py").write_text(Path(night_turn.__file__).read_text("utf-8"))
    done = subprocess.run([sys.executable, "-I", "-S", str(tmp_path / "scripts/night_turn.py"), "asked"], env={"GITHUB_OUTPUT": str(tmp_path / "out")}, check=True)
    assert done.returncode == 0 and (tmp_path / "out").read_text() == f"on={on}\n"


def test_both_sides_read_the_same_switch(monkeypatch, tmp_path):
    from scripts import cloud_night
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    assert night_turn.main(["asked"]) == 0
    assert ((tmp_path / "out").read_text() == "on=true\n") is cloud_night.START_PARTS
