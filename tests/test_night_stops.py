"""A night in Google Cloud that stops, played to its end: the programs that run the parts, choose the song, publish the page and say whose night it is, with GitHub's
page job after them. A machine that dies leaves the store, the bucket, the host and the lock as they are at that moment. Stand-ins for the model, the host, the
link and the edition: no network, no money. Every single place where the song can die is tried elsewhere, not here."""
import copy
import datetime as dt
from decimal import Decimal
import json
import os
import re
import time

import pytest

from scripts import cloud_parts, night_music, night_rows, night_turn, site_publish
from scripts import replay_by_measure as rm
from src.site_publish.nightly import Red
from src.sound import by_itself
from src.zeitgeist import run_record
from tests import test_replay_by_measure as measure
from tests.test_cloud_parts import START, SWITCHES
from tests.test_replay_by_measure import D1, three_nights   # noqa: F401  (its three stored editions)
from tests.test_replay_by_measure import D2 as DAY
from tests.test_site_publish_core import World, music_site
from tests.test_site_publish_runner import FakeBucket
from tests.test_sound_roles import Model

FRONT = "index.html"


class Killed(BaseException):
    """The machine is gone."""


class Host(World):
    """The page's outside. It has a piece when the music's own record says so."""

    def __init__(self, night, tmp):
        super().__init__(tmp)
        self.night, self.makes_quiet = night, True

    @property
    def tonight_plays(self):
        return bool((rm.night_record(self.night.store, DAY) or {}).get("title"))

    def now(self):
        return self.night.now

    def build(self, *given):
        self.night.at("build")
        return super().build(*given)

    def upload(self, folder):
        super().upload(folder)
        self.night.at("upload")


class Bucket(FakeBucket):
    name = "a-bucket"

    def push(self, kept):
        """As the real one: what a machine is working on (a folder with a dot) stays there, and a night's own .htaccess is kept."""
        self.objects = {path.relative_to(kept).as_posix(): path.read_bytes() for path in kept.rglob("*")
                        if path.is_file() and not path.relative_to(kept).parts[0].startswith(".")}


class Lock:
    """The one lock of the uploads (src/site_publish/shared_lock.py) with its rule for a holder whose time is over."""
    night = None

    def __init__(self, bucket, holder, seconds, token, over):
        self.holder, self.over = holder, over

    def take(self):
        held = self.night.lock
        if held not in (None, self.holder) and not self.over(held):
            raise site_publish.Held("another run holds the lock")
        self.night.lock = self.holder

    def release(self):
        if self.night.lock == self.holder:
            self.night.lock = None


class Night:
    def __init__(self, tmp, monkeypatch):
        self.tmp, self.patch = tmp, monkeypatch
        self.now = dt.datetime(*map(int, DAY.split("-")), 3, 57, tzinfo=night_turn.NEW_YORK)
        self.store, self.bucket, self.lock, self.link = measure.filled(), Bucket(), None, None
        self.dies, self.kept, self.asked, self.machines, self.link_fails = None, None, [], 0, False
        begin = night_rows.Row.begin

        def written(row):   # a machine dies later than its row is on its way
            begin(row)
            until = time.monotonic() + 20
            while not row._waiting.empty() or row._name not in self.store._run_records and time.monotonic() < until:
                time.sleep(.001)
        monkeypatch.setattr(night_rows.Row, "begin", written)
        self.host = Host(self, tmp)
        from src.site_publish import nightly
        kept = tmp / "seed" / "kept"
        nightly.keep(kept, D1, music_site(tmp / "seed" / D1, D1, False, "last"))
        self.bucket.push(kept)
        self.host.host = nightly.files(nightly.sealed(kept / D1))
        (tmp / "data").mkdir()
        (tmp / "config").mkdir()
        (tmp / by_itself.FILE).write_text("on\n")
        (tmp / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": DAY}]}))
        monkeypatch.setattr(night_turn, "ROOT", tmp)
        monkeypatch.setattr(site_publish, "today", lambda: DAY)
        monkeypatch.setattr(site_publish, "make_world", lambda: self.host)
        monkeypatch.setattr(site_publish, "make_bucket", lambda: self.bucket)
        monkeypatch.setattr(site_publish, "_store_write", lambda key, row: run_record.write_run_record(self.store, key, row))
        monkeypatch.setattr("src.site_publish.shared_lock.SharedLock", type("Tonight", (Lock,), {"night": self}))
        monkeypatch.setattr(night_turn.look, "__defaults__", (self.seconds, self.wait, night_turn.STOPPED))
        real = self.store.create_run_record

        def create(name, record):
            made = real(name, record | ({"written_at": self.now.isoformat()} if name == rm.LOCK_ID else {}))   # by the night's own clock
            if name == rm.LOCK_ID:
                self.at("song's lock")
            return made
        self.create = create

    # --- time, and the moment of death

    def seconds(self):
        return self.now.timestamp()

    def wait(self, seconds):
        self.now += dt.timedelta(seconds=seconds)

    def state(self):
        return copy.deepcopy(({name: value for name, value in self.store.__dict__.items() if isinstance(value, (dict, list, set))}, self.bucket.objects,
                              self.host.host, self.host.uploads, self.lock, self.link, self.asked))

    def at(self, place):
        if self.dies == place:
            self.dies, self.kept = None, self.state()
            raise Killed

    def back_to(self, state):
        held, self.bucket.objects, self.host.host, self.host.uploads, self.lock, self.link, self.asked = state
        self.store.__dict__.update(held)

    # --- the programs

    def step(self, script, env):
        """One step of the workflow file, as a program of its own."""
        with self.patch.context() as own:
            for name in list(os.environ):
                own.delenv(name)
            for name, value in ({"PATH": "/bin"} | env).items():
                own.setenv(name, value)
            if "night_music.py due" in script:
                self.at("start of the song")
                return night_music.due(self.now, lambda: self.store, self.tmp)
            if "night_music.py choose" in script:
                return self.choose()
            if words := re.search(r"site_publish\.py (--inputs|--after-stop)", script):
                return site_publish.main([words[1]])
            if "listening_link.py" in script:
                self.at("link")
                if self.link_fails:
                    return 1
                self.link = DAY if f"page {DAY}" in self.host.host.get(FRONT, b"").decode() else None
            return 0

    def choose(self):
        def before(*given, **more):
            self.asked.append(self.where)
            if len(self.asked) == 3:
                self.at("third question")
            return ask(*given, **more)
        model = Model(readers=[lambda prompt: {str(n): {"night": "none"} for n in range(1, 30)}] * 60)
        ask = model.models.generate_content
        model.models = type("Models", (), {"generate_content": staticmethod(before), "count_tokens": None})()

        def replay(words):
            assert words == ["run", "--month-usd", "7.75", DAY]
            with self.patch.context() as own:
                own.setattr(self.store, "create_run_record", self.create, raising=False)
                return rm.run_replay(self.store, measure.fakes(model), [DAY], max_usd=Decimal("7.75"), now=lambda: measure.NOON, by_month=True)["stopped"]
        return night_music.choose(DAY, "7.75", self.now, lambda: self.store, replay)

    def machine(self, where):
        self.where, self.machines = where, self.machines + 1
        self.patch.setattr(site_publish, "WORK", self.tmp / f"machine-{self.machines}")

    # --- the two sides

    def google(self, *parts):
        """The chain as deploy/parts/start.py runs it: the next one starts whatever became of this one, unless its machine is gone."""
        for part in parts or ("music", "page", "link"):
            self.machine("google")
            started = self.now.astimezone(dt.timezone.utc)   # as the machine reads its clock; the lock knows it by this

            def run(script, given, seconds, lost=None):
                self.wait(60)
                return "failure" if self.step(script, given) else "success"
            turn = night_turn.Google(self.store, DAY, part, self.seconds, self.wait)
            turn.keep_on = lambda: None
            try:
                cloud_parts.main([part], START, run=run, now=started, switches=lambda bucket, now: SWITCHES, keys=lambda wanted: {name: f"value-of-{name}" for name in wanted}, turn_of=lambda *_: turn, starts=lambda root: True)
            except Killed:
                self.back_to(self.kept)
                return

    def github(self, hour, minute, event="schedule"):
        """GitHub's page job: its look, and what the file does with the answer."""
        self.now = max(self.now, self.now.replace(hour=hour, minute=minute))
        self.machine("github")
        out = self.tmp / f"out-{self.machines}"
        with self.patch.context() as own:
            own.setenv("GITHUB_OUTPUT", str(out))
            own.setenv("GITHUB_EVENT_NAME", event)
            failed = night_turn.main(["look"], self.now, lambda: self.store)
        said = dict(line.split("=") for line in out.read_text().split())
        assert not (failed and said["make"])
        if not said["make"]:
            return "told" if failed else "left alone"
        env = {"GITHUB_RUN_ID": f"99{self.machines}", "SITE_PUBLISH": "on", "SITE_FRONT": "on", "SITE_KEPT_BUCKET": "gs://b", "NIGHT_TAKEN": said["taken"], "GITHUB_OUTPUT": str(out)}
        self.step("night_music.py due", env)
        self.due = "true" if "due=true" in out.read_text() else "false"
        if self.due == "true":
            self.step("night_music.py choose", env)
        if red := self.step("site_publish.py --inputs", env):
            self.step("site_publish.py --after-stop", env)
        self.step("listening_link.py", env)
        return "red" if red else "made"

    def form(self):
        """Somebody starts GitHub's page job by hand, once the choice is on main: it asks neither whose night it is nor for a song."""
        self.machine("github")
        env = {"GITHUB_RUN_ID": f"99{self.machines}", "SITE_PUBLISH": "on", "SITE_FRONT": "on", "SITE_KEPT_BUCKET": "gs://b", "WANT_ACTION": "tonight"}
        if red := self.step("site_publish.py --inputs", env):
            self.step("site_publish.py --after-stop", env)
        self.step("listening_link.py", env)
        return "red" if red else "made"

    def morning(self):
        return [self.github(4, 25, "workflow_run"), *(self.github(hour, 50) for hour in (4, 5, 6, 7))]

    def up(self):
        front = self.host.host[FRONT].decode()
        return re.search(r"\d{4}-\d\d-\d\d", front)[0], "audio" in front

    def rows(self):
        return [re.sub(r", \d+ min", "", line.split(": ")[1]) for line in night_rows.lines(self.store, DAY, ("music", "page", "link"), self.seconds())]


@pytest.fixture
def night(tmp_path, monkeypatch):
    return Night(tmp_path, monkeypatch)


def test_a_night_without_a_stop_is_googles_alone(night):
    night.google()
    assert night.up() == (DAY, True) and night.link == DAY and set(night.asked) == {"google"}
    sent = list(night.host.uploads)
    assert night.morning() == ["left alone"] * 5 and night.host.uploads == sent and night.rows() == ["done"] * 3


@pytest.mark.parametrize("place, looks, plays, asked, rows", [
    # nobody had asked for a song yet: GitHub chooses it
    (None, ["made"], True, {"github"}, ["never got to its first step"] * 3),
    ("start of the song", ["made"], True, {"github"}, ["broke off", "never got to its first step", "never got to its first step"]),
    # its lock was taken, or a question had gone out: nobody asks again, and the page is quiet
    ("song's lock", ["made"], False, set(), ["broke off", "never got to its first step", "never got to its first step"]),
    ("third question", ["made"], False, {"google"}, ["broke off", "never got to its first step", "never got to its first step"]),
    # the page was being built: GitHub makes it, with the song that was paid
    ("build", ["made"], True, {"google"}, ["done", "broke off", "never got to its first step"]),
])
def test_a_machine_that_dies_before_the_upload_costs_no_page_and_nothing_is_paid_twice(night, place, looks, plays, asked, rows):
    if place:
        night.dies = place
        night.google()
    found = night.morning()
    assert found == looks + ["left alone"] * (5 - len(looks))
    assert night.up() == (DAY, plays) and night.link == DAY and set(night.asked) == asked and night.rows() == rows
    assert night.host.uploads.count("front") <= 1 and len(night.host.uploads) == 2


def test_a_machine_that_dies_during_the_upload_gets_last_nights_page_back_and_no_second_upload(night):
    night.dies = "upload"
    night.google()
    # the first look puts last night back, the second one finds an upload that broke off and sends nothing: a person looks first, and every later look says so
    assert night.lock and night.morning() == ["red", "red"] + ["told"] * 3
    assert night.up() == (D1, False) and night.link is None and night.asked.count("github") == 0
    assert len(night.host.uploads) == 2 and night.lock is None   # tonight's that broke off, and last night's
    assert night.rows() == ["done", "broke off", "never got to its first step"]


@pytest.mark.parametrize("back", [True, False])
def test_a_page_that_went_up_wrong_in_google_is_told_by_every_look_and_sent_by_none(night, monkeypatch, back):
    real = night.host.live_equals

    def live(folder, only=None, **more):   # tonight's is wrong on the host; the page of last night goes back up, or is wrong too
        return False if night.host.uploads and (len(night.host.uploads) == 1 or not back) else real(folder, only, **more)
    monkeypatch.setattr(night.host, "live_equals", live)
    night.google()
    sent = list(night.host.uploads)
    assert night.morning() == ["told"] * 5 and night.host.uploads == sent and set(night.asked) == {"google"}


def test_a_store_that_is_silent_all_morning_is_told_by_every_look_and_the_next_one_with_an_answer_makes_the_page(night, monkeypatch):
    night.dies = "build"
    night.google()
    with monkeypatch.context() as silent:
        for name in ("load_run_record", "save_run_record", "create_run_record"):
            silent.setattr(night.store, name, lambda *given: (_ for _ in ()).throw(OSError()))
        assert night.morning()[:4] == ["told"] * 4 and night.host.uploads == []
    assert night.github(7, 55) == "made" and night.up() == (DAY, True) and set(night.asked) == {"google"}


def test_a_song_that_ends_with_a_fault_leaves_a_quiet_page_at_once(night, monkeypatch):
    monkeypatch.setattr(night, "choose", lambda: 1)
    night.google()
    assert night.up() == (DAY, False) and night.link == DAY and night.rows() == ["failed, the choice of the song", "done", "done"] and night.morning() == ["left alone"] * 5


def test_a_page_that_ends_before_its_upload_is_tried_again_by_githubs_later_looks(night):
    night.host.build_red = True
    night.google()
    assert night.up() == (D1, False) and night.link is None and night.rows() == ["done", "failed, the page's checks and upload", "done"]
    assert [night.github(4, 25, "workflow_run"), night.github(4, 50)] == ["red", "red"]
    night.host.build_red = False   # by then what was missing is there
    assert [night.github(5, 50), night.github(6, 50)] == ["made", "left alone"]
    assert night.up() == (DAY, True) and night.link == DAY and set(night.asked) == {"google"} and len(night.host.uploads) == 2


def test_a_link_that_is_lost_leaves_the_page_up_and_the_night_to_the_links_own_job(night):
    night.dies = "link"
    night.google()
    assert night.up() == (DAY, True) and night.link is None and night.morning() == ["left alone"] * 5
    assert night.rows() == ["done", "done", "broke off"]
    night.machine("github")
    night.step("listening_link.py", {})   # listening_link.yml, every hour of the morning; that this is safe beside visitors is in tests/test_cloud_clashes.py
    assert night.link == DAY


def test_a_store_that_is_silent_for_the_rows_changes_nothing_in_the_night(night, monkeypatch):
    real = night.store.save_run_record

    def save(name, record):
        if name.startswith("night_part:"):
            raise OSError
        real(name, record)
    monkeypatch.setattr(night.store, "save_run_record", save)
    night.google()
    assert night.up() == (DAY, True) and night.link == DAY and night.morning() == ["left alone"] * 5


def test_a_machine_that_dies_just_before_a_look_is_left_to_the_next_one(night):
    night.now = night.now.replace(hour=4, minute=20)
    night.dies = "build"
    night.google("page")
    assert night.morning() == ["left alone", "made"] + ["left alone"] * 3 and night.up()[0] == DAY and len(night.host.uploads) == 2


def test_after_95_minutes_a_dead_songs_lock_no_longer_counts_but_a_question_that_went_out_does(night):
    night.dies = "song's lock"
    night.google()
    assert night.github(5, 50) == "made" and night.up() == (DAY, True) and set(night.asked) == {"github"}   # nothing had been asked or paid


def test_a_question_that_went_out_counts_at_any_hour(night):
    night.dies = "third question"
    night.google()
    asked = list(night.asked)
    assert night.github(5, 50) == "made" and night.up() == (DAY, False) and night.asked == asked and night.due == "false"


def test_a_link_that_fails_leaves_the_page_up(night):
    night.link_fails = True
    night.google()
    assert night.up() == (DAY, True) and night.link is None and night.rows() == ["done", "done", "failed, the link"] and night.morning() == ["left alone"] * 5


@pytest.mark.parametrize("by_hand", [True, False])
def test_a_night_that_nobody_chose_waits_whole_and_goes_up_after_the_choice(night, by_hand):
    """Until the art director runs alone, a person looks first and then puts the choice on main. GitHub's next look sends the page, or a start by hand does."""
    night.host.choice = night.host.asked = None
    night.google()
    asked = list(night.asked)
    assert night.up() == (D1, False) and night.link is None and night.lock is None and night.rows() == ["done"] * 3
    assert night.morning()[:2] == ["made", "made"] and night.host.uploads == [] and night.up() == (D1, False)   # built and walked again, and nothing sent
    night.host.choice = night.host.asked = "taken"
    assert (night.form() if by_hand else night.github(7, 50)) == "made" and night.up() == (DAY, True) and night.link == DAY
    assert night.asked == asked and len(night.host.uploads) == 2 and night.lock is None
    assert night.github(7, 55) == "left alone" and night.form() == "made" and len(night.host.uploads) == 2
