"""An edition made in Google Cloud while visitors move and vote on GitHub, without the queue that orders them today.

Each clash runs the real nightly refresh, the real publisher, the real visitor job and real git on one made-up store. Two lanes run
at once: the cloud's edition, and GitHub's own queue with the visitors' jobs in it. A lane gives way at every read, write and git
call, and a clock that only the simulation moves decides who goes next. So a seed always gives the same clash, and none takes long.

ZEITGEIST_CLASHES sets how many are run. The pass mark of the move is 200. The second test does the same for the README's link.
"""
from __future__ import annotations

import copy
import json
import os
import random
import shutil
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import cloud_night, listening_link, process_visitor_event, publish_readme
from scripts import refresh_daily_digest as daily
from scripts.build_readme import build_all_readmes
from src import state_store
from src.game.engine import create_initial_game_state
from src.zeitgeist import edition_execution, owner_alert
from src.zeitgeist.adk_pipeline import ZeitgeistADKOrchestrator

CLASHES = int(os.environ.get("ZEITGEIST_CLASHES", "12"))
OLD, NEW = "2026-10-29", "2026-10-30"
START = datetime(2026, 10, 30, 7, 47, tzinfo=timezone.utc)
SLUG = "Siyuan-Zhu/readme-live-sandbox"
PREFIX = "staging_"
PROFILE = PREFIX + "profile_state"
CLOUD = cloud_night.machine({"CLOUD_RUN_JOB": "zeitgeist-engine", "CLOUD_RUN_EXECUTION": "zeitgeist-engine-7xk2p", "TARGET_REPOSITORY": SLUG}, START, "a" * 40)
GITHUB = {"GITHUB_RUN_ID": "1001", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_EVENT_NAME": "schedule"}
# How long things take, in seconds from and to: what the runs of December 2026 show, with room above.
READ, WRITE, GIT, PUSH = (0.05, 0.4), (0.1, 0.8), (0.3, 3), (1, 5)
SETUP, MAKING, RECORDS, STEP = (25, 60), (20, 60), (3, 130), (2, 12)
ON_GITHUB, AT_ONCE = SETUP, (0, 0)
MET = {}   # for each kind of clash: how many were run, met in the store, met at the push


class Turns:
    """Lanes that take turns on a clock of their own: the lane whose next moment comes first goes on, the others stand still."""

    def __init__(self, seed: int):
        self.random, self.now, self.ready, self.turn = random.Random(seed), 0.0, {}, None
        self.changed, self.lanes, self.faults = threading.Condition(), {}, []

    def lane(self, name, work, at):
        def body():
            try:
                self._until(name, at)
                work()
            except BaseException as error:
                self.faults.append(error)
            finally:
                with self.changed:
                    del self.ready[name]
                    self._next()
        self.ready[name] = at
        self.lanes[name] = threading.Thread(target=body, name=name, daemon=True)

    def _next(self):
        self.turn = min(self.ready, key=self.ready.get, default=None)
        if self.turn is not None:
            self.now = max(self.now, self.ready[self.turn])
        self.changed.notify_all()

    def _until(self, name, moment):
        with self.changed:
            self.ready[name] = moment
            self._next()
            assert self.changed.wait_for(lambda: self.turn == name, timeout=60), "the simulation stands still"

    def takes(self, span):
        name = threading.current_thread().name
        if name in self.ready:
            self._until(name, self.now + self.random.uniform(*span))

    def sleep(self, seconds):
        self.takes((seconds, seconds))

    def run(self):
        with self.changed:
            for thread in self.lanes.values():
                thread.start()
            self._next()
        for thread in self.lanes.values():
            thread.join(120)
        if self.faults:
            raise self.faults[0]


class Store:
    """The documents, with a revision each: a commit goes in whole, and only while every revision read still stands."""

    def __init__(self, turns, docs):
        self.turns, self.docs = turns, {path: (copy.deepcopy(value), 1) for path, value in docs.items()}
        self.met = 0   # commits refused because the other lane had written in between

    def collection(self, name):
        def document(doc_id):
            def get():
                self.turns.takes(READ)
                value, revision = self.docs.get((name, doc_id), (None, None))
                value = copy.deepcopy(value)
                return SimpleNamespace(exists=value is not None, to_dict=lambda: copy.deepcopy(value), update_time=revision and f"r{revision}")

            def put(value):
                self.turns.takes(WRITE)
                self.docs[name, doc_id] = (copy.deepcopy(value), self.docs.get((name, doc_id), (0, 0))[1] + 1)
            return SimpleNamespace(get=get, set=put)
        return SimpleNamespace(document=document, stream=lambda: [])

    def commit_documents(self, writes):
        self.turns.takes(WRITE)
        for name, doc_id, _, seen in writes:
            _, revision = self.docs.get((name, doc_id), (None, None))
            if (revision and f"r{revision}") != seen.update_time:
                self.met += 1
                raise state_store.PublicationConflict("changed")
        for name, doc_id, value, _ in writes:
            before, revision = self.docs.get((name, doc_id), ({}, 0))
            self.docs[name, doc_id] = ({**before, **copy.deepcopy(value)}, revision + 1)

    def __getitem__(self, path):
        return self.docs[PROFILE, path][0]


def git(folder, *words):
    return subprocess.run(["git", *words], cwd=folder, check=True, capture_output=True, text=True).stdout


@pytest.fixture(scope="module")
def yesterday(tmp_path_factory):
    """A repository with yesterday's edition in it, made by the real pipeline from its offline sources, and its documents."""
    folder = tmp_path_factory.mktemp("yesterday")
    root = folder / "first"
    (root / "config").mkdir(parents=True)
    (root / "config/orbit_sources.json").write_text('{"active_interjection":{"enabled":false}}')
    with pytest.MonkeyPatch.context() as patch:
        _offline(patch)
        ZeitgeistADKOrchestrator(root).run(OLD, prefer_visual_mode="blueprint", offline_demo=True)
        shutil.rmtree(root / ".publication-recovery", ignore_errors=True)
        build_all_readmes(root)
    pulse = json.loads((root / "data/zeitgeist_state.json").read_text())
    (root / ".gitignore").write_text(".publication-recovery/\n.daily-outcomes/\n")
    git(folder, "init", "-q", "--bare", "-b", "main", "origin.git")
    git(root, "init", "-q", "-b", "main")
    git(root, "remote", "add", "origin", str(folder / "origin.git"))
    docs = {
        (PROFILE, "daily_pulse"): pulse, (PROFILE, "active_game"): {**create_initial_game_state(), "state_version": 1},
        (PROFILE, "elo_ledger"): {"state_version": 0, "players": {}, "recent_rounds": [], "bot_elo": 1200},
        (PROFILE, "bot_memory"): {"states": {}, "games_learned": 0}, (PROFILE, "game_rate_limits"): {"users": {}},
        (PROFILE, "orbit_roster"): {"handles": {}}, (PREFIX + "pulse_history", OLD): pulse["published_pulse"],
        (PREFIX + "pulse_feed", "v1"): json.loads((root / "data/pulse_feed.json").read_text()),
        (PREFIX + "pulse_votes", OLD): pulse["visitor_mood_tally"],
    }
    with pytest.MonkeyPatch.context() as patch:
        _offline(patch)
        store = _adapter(Store(Turns(0), docs), root)
        build_all_readmes(root, state_store=store)
    git(root, "add", "-A")
    git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "yesterday")
    git(root, "push", "-q", "origin", "main")
    return SimpleNamespace(origin=folder / "origin.git", docs=docs, pulse=pulse)


def _offline(patch):
    for name, value in {"STATE_STORE_BACKEND": "json", "ZEITGEIST_OFFLINE_DEMO": "1", "ZEITGEIST_LIVE_UNSPLASH": "0", "ZEITGEIST_LIVE_LLM": "0",
                        "TARGET_REPO_SLUG": SLUG, "GITHUB_REF_NAME": "main", "PULSE_VOTE_SALT": "made up"}.items():
        patch.setenv(name, value)
    for name in ("GEMINI_API_KEY", "GITHUB_ACTIONS", "GITHUB_REPOSITORY", "ZEITGEIST_TRACK_EXECUTION", "GITHUB_EVENT_PATH"):
        patch.delenv(name, raising=False)


def _adapter(documents, root):
    return state_store.FirestoreStateStore(client=documents, collection_prefix=PREFIX, canonical_only=True,
                                           mirror_store=state_store.JsonFileStateStore(repo_root=root))


class Clash:
    def __init__(self, seed, folder, yesterday, patch):
        self.turns, self.folder, self.paid, self.jobs, self.stopped, self.refused = Turns(seed), folder, [], [], [], 0
        self.origin, self.yesterday = folder / "origin.git", yesterday
        shutil.copytree(yesterday.origin, self.origin)
        self.documents = Store(self.turns, yesterday.docs)
        _offline(patch)
        real, turns = subprocess.run, self.turns

        def run(command, **kwargs):
            turns.takes(PUSH if command[1] == "push" else GIT if command[1] in {"fetch", "worktree"} else (0, 0))
            result = real(command, **{"capture_output": True, **kwargs})
            self.refused += command[1] == "push" and result.returncode != 0
            return result
        patch.setattr(state_store, "subprocess", SimpleNamespace(run=run))
        patch.setattr(state_store, "get_state_store", lambda repo_root=None, **_: _adapter(self.documents, repo_root))
        patch.setattr(publish_readme, "git_commit_and_push_with_retry", partial(state_store.git_commit_and_push_with_retry, sleep_fn=turns.sleep))
        patch.setattr(owner_alert, "emit", lambda entry, **_: True)
        clash = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clash.now()
        patch.setattr(edition_execution, "datetime", Clock)
        self.mine = threading.local()
        patch.setattr(publish_readme, "os", SimpleNamespace(environ=SimpleNamespace(get=lambda name, default=None: self.mine.env.get(name, default))))

    def now(self):
        return START + timedelta(seconds=self.turns.now)

    def checkout(self):
        root = self.folder / f"checkout{len(list(self.folder.iterdir()))}"
        git(self.folder, "clone", "-q", str(self.origin), str(root))
        return root

    def edition(self, env, name):
        """One start of the nightly run, as the job does it: fetch main, refresh, publish."""
        self.mine.env = {**env, "ZEITGEIST_TRACK_EXECUTION": "1", "FIRESTORE_COLLECTION_PREFIX": PREFIX}
        root = self.checkout()
        self.turns.takes(SETUP)
        store = _adapter(self.documents, root)

        def runner(command, **_):
            self.turns.takes(STEP)
            if command[1] == "scripts/run_zeitgeist.py":
                self.paid.append(name)
                self.turns.takes(MAKING)
                ZeitgeistADKOrchestrator(root, store).run(NEW, prefer_visual_mode="blueprint", offline_demo=True)
                # Git takes two files of one size and one second for the same file. A real night has seconds between them.
                for file in root.rglob("*"):
                    if ".git" not in file.parts:
                        os.utime(file, (self.now().timestamp(),) * 2)
                self.turns.takes(RECORDS)
            elif command[1] == "scripts/build_readme.py":
                build_all_readmes(root, state_store=store)
        made = daily.refresh(root, env={**self.mine.env, "GITHUB_SHA": "a" * 40}, now=self.now(), store=store, runner=runner)
        if made:
            self.turns.takes(STEP)
            assert publish_readme.main(["--message", "edition", "--repo-root", str(root)]) == 0, "the edition was not published"
        return made

    def visitor(self, number, kind, setup=ON_GITHUB):
        """One visitor's job, as GitHub does it: fetch main, apply the move or the vote, publish, tell the visitor."""
        self.mine.env = {}
        begun, root = self.turns.now, self.checkout()
        self.turns.takes(setup)
        store, game = _adapter(self.documents, root), self.documents["active_game"]
        if kind == "move":
            column = next(c for c in self.turns.random.sample(range(7), 7) if game["board"][0][c] in ("", None, ".", "E", " ", 0))
            title = f"game:move:connect4:col{column + 1}:turn={game['turn']}"
        else:
            title = f"pulse:vote:{self.turns.random.choice(['spot_on', 'too_sunny', 'too_heavy'])}"
        result = self.folder / f"result{number}.json"
        job = {"kind": kind, "title": title, "day": self.documents["daily_pulse"]["date"]}
        self.jobs.append(job)
        try:
            process_visitor_event.main(["--repo-root", str(root), "--login", f"visitor{number}", "--title", title, "--issue-number", str(number),
                                        "--repo-slug", SLUG, "--result-file", str(result)], store=store)
            self.turns.takes(STEP)
            job["published"] = publish_readme.main(["--message", f"visitor {number}", "--repo-root", str(root)]) == 0
        except Exception as error:
            job["fault"] = f"{type(error).__name__}: {error}"
        job["result"] = json.loads(result.read_text()) if result.exists() else {}
        job["seconds"], job["day_after"] = self.turns.now - begun, self.documents["daily_pulse"]["date"]

    def start(self, env, name):
        """A start of the night, from the cloud or by GitHub's own clock. The one that finds the other at work stops."""
        try:
            self.edition(env, name)
        except (RuntimeError, ValueError) as error:
            self.stopped.append((name, str(error)))

    def run(self, patch=None):
        """With a patch the edition hardly waits between its steps and the first visitor comes right in them, so that they meet in the store.
        At the push they don't meet: a visitor who comes after the edition is stored waits until its pictures are on main."""
        if patch:
            self.at_once(patch, SETUP=(0, 1), MAKING=(0, 1), RECORDS=(0, 1), STEP=(0, 0.5))
        jobs = [self.turns.random.choice(["move", "vote"]) for _ in range(self.turns.random.randint(1, 4))]
        if self.turns.random.random() < 0.3:
            jobs.insert(self.turns.random.randint(0, len(jobs)), "start")

        def queue():
            for number, kind in enumerate(jobs, 1):
                self.start(GITHUB, "github") if kind == "start" else self.visitor(number, kind, AT_ONCE if patch and number == 1 else ON_GITHUB)
        self.turns.lane("edition", lambda: self.start(CLOUD, "cloud"), 0.0)
        # The visitors arrive so that their jobs meet the minutes in which the edition is stored and pushed.
        self.turns.lane("visitors", queue, self.turns.random.uniform(0, 9 if patch else 120))
        self.turns.run()

    def at_once(self, patch, **waits):
        """Shorter waits, and origin writes down every push, so that one which threw another away shows."""
        for name, span in waits.items():
            patch.setitem(globals(), name, span)
        git(self.origin, "config", "core.logAllRefUpdates", "always")

    def nothing_thrown_away(self):
        return set(git(self.origin, "reflog", "show", "--format=%H", "main").split()) <= set(git(self.origin, "log", "--format=%H", "main").split())

    def link(self, patch, twice=False):
        """The link's part in Google Cloud: fetch main, link the night's page in the store, build, publish. The page answers.

        Nobody waits before the first writes here, so that the link's and the first visitor's meet. The visitors after that take
        as long as they do on GitHub. twice: GitHub's own link job, which runs every hour, starts in the same seconds, ahead of the visitors in GitHub's queue."""
        self.at_once(patch, STEP=(0, 2))
        self.links = []
        patch.setattr(listening_link, "_outputs", lambda changed, check, date, **_: setattr(self.mine, "said", (changed, date)))
        patch.setattr(listening_link, "_verify", lambda *_: SimpleNamespace(state="music", answered=True, reason=""))

        def job():
            self.mine.env = {}
            root = self.checkout()
            store = _adapter(self.documents, root)
            assert listening_link.main(["--switch", "on"], store=store, now=self.now(), readme=(root / "README.md").read_text()) == 0
            changed, date = self.mine.said
            self.links.append(changed)
            assert date == OLD and (changed or twice)
            if not changed:
                return   # the other one had linked it already
            self.turns.takes(STEP)
            build_all_readmes(root, state_store=store)
            self.turns.takes(STEP)
            assert publish_readme.main(["--message", "link", "--repo-root", str(root)]) == 0, "the link was not published"

        def queue():
            if twice:
                job()
            # Only a vote writes the document that the link stands in, so the first visitor votes.
            later = [self.turns.random.choice(["move", "vote"]) for _ in range(self.turns.random.randint(0, 3))]
            for number, kind in enumerate(["vote", *later], 1):
                self.visitor(number, kind, AT_ONCE if number == 1 else ON_GITHUB)
        self.turns.lane("link", job, self.turns.random.uniform(1.2, 2.2))   # a vote reads that document later in its job than the link does
        self.turns.lane("visitors", queue, self.turns.random.uniform(0, 4) if twice else self.turns.random.uniform(0, 0.2))
        self.turns.run()

    def published(self):
        """What main says after each push, oldest first."""
        found = []
        for commit in git(self.origin, "log", "--reverse", "--format=%H", "main").split():
            game, pulse = (json.loads(git(self.origin, "show", f"{commit}:data/{name}")) for name in ("game_state.json", "zeitgeist_state.json"))
            found.append((pulse["date"], sum(pulse["visitor_mood_tally"].values()), game["turn"], pulse["publication_id"]))
        return found


def note(kind, night):
    runs, store, push = MET.get(kind, (0, 0, 0))
    MET[kind] = runs + 1, store + (night.documents.met > 0), push + (night.refused > 0)


@pytest.fixture
def clash(tmp_path, yesterday, monkeypatch):
    return lambda seed: Clash(seed, tmp_path, yesterday, monkeypatch)


@pytest.mark.parametrize("close", [False, True])
@pytest.mark.parametrize("seed", range(CLASHES))
def test_no_move_is_lost_no_edition_is_made_twice_and_no_push_undoes_another(clash, seed, close, monkeypatch):
    night = clash(seed)
    night.run(monkeypatch if close else None)
    documents, pulse = night.documents, night.documents["daily_pulse"]
    moves = [job for job in night.jobs if job["kind"] == "move"]
    polls = [job for job in night.jobs if job["kind"] == "vote" and job["result"].get("status") == "recorded_vote"]

    # Every visitor's job ended well, and what it told the visitor is true.
    assert [job for job in night.jobs if job.get("published") is not True] == []
    assert all(job["result"].get("accepted") is True for job in moves), moves
    # A vote belongs to the edition that the visitor saw. It is refused, and never moved, when the next one is stored in that moment.
    refused = [job for job in night.jobs if job not in moves and job not in polls]
    assert all((job["result"].get("status"), job["day"], job["day_after"]) == ("ignored", OLD, NEW) for job in refused), refused
    assert all(job["seconds"] < 280 for job in night.jobs), "GitHub ends a visitor's job after five minutes"
    # Nothing is lost in the store.
    receipts = [value for (name, _), (value, _) in documents.docs.items() if name == PREFIX + "processed_events"
                and value.get("event_type") == "github_issue_game"]
    assert len(receipts) == len(moves)
    # A new edition starts with the votes of the one before it, so every accepted vote is in the last count, whichever day it was for.
    assert sum(pulse["visitor_mood_tally"].values()) == sum(night.yesterday.pulse["visitor_mood_tally"].values()) + len(polls)
    # One edition, paid once, whoever started it.
    assert night.paid in (["cloud"], ["github"]) and pulse["date"] == NEW
    assert night.paid[0] not in dict(night.stopped), night.stopped
    claim = documents.docs[PREFIX + "editorial_executions", NEW][0]
    assert (claim["stage"], claim["attempt"], claim["publication_id"]) == ("published", 1, pulse["publication_id"])
    # Main never goes back: not the day, not the votes of a day, not the board.
    seen = night.published()
    assert [day for day, *_ in seen] == sorted(day for day, *_ in seen)
    for earlier, later in zip(seen, seen[1:]):
        assert later[2] >= earlier[2] and (later[0] != earlier[0] or later[1] >= earlier[1])
    assert not close or night.nothing_thrown_away()
    # At the end main shows exactly what the store holds.
    assert seen[-1] == (NEW, sum(pulse["visitor_mood_tally"].values()), documents["active_game"]["turn"], pulse["publication_id"])
    if close:
        note("edition", night)


@pytest.mark.parametrize("seed, twice", [*((seed, False) for seed in range(CLASHES)), *((seed, True) for seed in range(CLASHES // 3))])
def test_the_link_from_the_cloud_and_visitors_on_github_undo_nothing_of_each_other(clash, seed, twice, monkeypatch):
    night = clash(seed)
    night.link(monkeypatch, twice)
    documents, pulse = night.documents, night.documents["daily_pulse"]
    assert all(job.get("published") is True and (job["result"].get("accepted") is True or job["result"].get("status") == "recorded_vote") for job in night.jobs), night.jobs
    receipts = [path for path, (value, _) in documents.docs.items() if path[0] == PREFIX + "processed_events" and value.get("event_type") == "github_issue_game"]
    assert len(receipts) == sum(job["kind"] == "move" for job in night.jobs)
    votes = sum(job["kind"] == "vote" for job in night.jobs)
    assert sum(pulse["visitor_mood_tally"].values()) == sum(night.yesterday.pulse["visitor_mood_tally"].values()) + votes
    assert pulse["listening_page"]["date"] == OLD
    # Main never goes back, ends as the store says, and a link that was there once stays.
    seen = night.published()
    assert [turn for *_, turn, _ in seen] == sorted(turn for *_, turn, _ in seen) and [count for _, count, *_ in seen] == sorted(count for _, count, *_ in seen)
    assert seen[-1] == (OLD, sum(pulse["visitor_mood_tally"].values()), documents["active_game"]["turn"], pulse["publication_id"])
    commits = git(night.origin, "log", "--reverse", "--format=%H", "main").split()
    assert night.nothing_thrown_away()
    linked = [f"readmeproject.app/{OLD}/" in git(night.origin, "show", f"{commit}:README.md") for commit in commits]
    assert linked[-1] and linked == sorted(linked)
    assert len(night.links) == 1 + twice
    note("both links" if twice else "link", night)


def test_they_really_met():
    """A clash in which nobody met proves nothing. So a change of the timing can't empty the tests above unseen."""
    print(MET)
    link, both, edition = MET.get("link", (0, 0, 0)), MET.get("both links", (0, 0, 0)), MET.get("edition", (0, 0, 0))
    assert link[0] < 12 or (link[1] >= link[0] / 4 and link[2] >= link[0] / 4), link
    assert both[0] < 4 or both[1] + both[2] >= both[0] / 4, both
    assert edition[0] < 40 or edition[1] >= edition[0] / 20, edition
