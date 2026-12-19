"""Reliability of the night's music job against real git and a process that dies.

Real: the job's own code (scripts/choose_music.py main(), the push, the join and the checks), git, a bare repository as the
only remote, and a child process that is killed with SIGKILL at numbered steps. Fake: the models, the music service, the
embedding, and the private store. Nothing here reaches a network: every child blocks sockets.

What the store fake assumes about Firestore (the code relies on exactly this):
  * a create of one document is atomic and fails when the document exists (done here with a hard link);
  * a set of one document replaces it whole and the last writer wins (done with a rename);
  * a read after a write is strongly consistent, also across processes;
  * a killed write either landed whole or did not land;
  * there is no multi-document transaction (the code uses none);
  * a list of records is a read of the whole collection at one time.
The spend guard's own ledger is a plain in-process fake: a kill loses its open reservations.

By default a small set of steps and rounds is run. EGM_SOUND_RELIABILITY=1 runs every step, every round and the sixty nights
(about 500 cases, several minutes, forked processes and real git: run it alone).
The nights of the soak use SEED, below. A night is GOOD when the remote shows a page that agrees with its record files, and
every promise holds; SILENT when the remote shows no page where the half is stored and the switches are on, and nothing false;
WRONG when any promise is broken or the files disagree.
"""
from __future__ import annotations

import hashlib
import functools
import io
import json
import os
import random
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, unquote

import pytest

from scripts import choose_music as cm
from src.sound import catalogue, handover, parts, public_state, withdrawn
from src.state_store import FirestoreStateStore, _evidence_archive_id, _newest_run_records, _run_record_id
from src.zeitgeist import run_record
from tests import listen_records
from tests import test_choose_music as tcm
from tests.listen_records import feed_entry, half_of
from tests.test_listen_handover import webp

DAY = "2026-12-19"
SEED = 20261218  # the soak: fixed, written down
NIGHT_CALLS, CALL_USD_FAKE = 3, 0.03
PIECE, RECORDING = public_state.PIECE_FILES
PAGE_FOLDER = "data/listen/"
PARENT_PID = os.getpid()
# The promises, as they are counted in the table: number of cases that checked it, and how many were broken.
FULL = os.environ.get("EGM_SOUND_RELIABILITY") == "1"
whole_run_only = pytest.mark.skipif(not FULL, reason="the whole run: set EGM_SOUND_RELIABILITY=1")
PROMISES = ("1 pay", "2 taken down", "3 edition files", "4 no half night", "5 switches off", "6 next start good")
TALLY = {name: [0, 0] for name in PROMISES}


def job_owned(path):
    return path in (PIECE, RECORDING) or path.startswith(PAGE_FOLDER)


@pytest.fixture(autouse=True)
def quiet_git_and_flags(monkeypatch, tmp_path):
    """Nothing of the machine's own git setup, no prompt, no real address; the switches are set by each start."""
    for name, value in {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
                        "HOME": str(tmp_path)}.items():
        monkeypatch.setenv(name, value)
    for name in (cm.SWITCH, "ZEITGEIST_LISTEN_PAGE", cm.JOB_STARTED, *public_state.IDENTITY):
        if name != "GIT_TERMINAL_PROMPT":
            monkeypatch.delenv(name, raising=False)  # so that the job's commits carry the job's own address or fail


EDITION = ("-c", "user.name=edition", "-c", "user.email=edition.invalid")


def git(*args, cwd=None, check=True):
    done = subprocess.run(["git", *EDITION, *args], cwd=cwd, capture_output=True, timeout=60)
    if check and done.returncode:
        raise AssertionError(f"git {args}: {done.stderr.decode()}")
    return done


# The store: one file per document, shared by every process.


class FileStore(FirestoreStateStore):
    """Run records and the evidence archive in files, so that a second process sees what the first wrote."""

    def __init__(self, folder, chaos=None):  # no client: the parent's own setup is not called on purpose
        self.folder, self.chaos = Path(folder), chaos
        for part in ("run", "archive"):
            (self.folder / part).mkdir(parents=True, exist_ok=True)

    def _file(self, part, doc_id):
        return self.folder / part / quote(doc_id, safe="")

    def _put(self, part, doc_id, document, create):
        label = f"store.{'create' if create else 'save'} {doc_id.split(':')[0]}"
        if self.chaos:
            self.chaos.step("before:" + label, write=True)
        path = self._file(part, doc_id)
        temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        temporary.write_text(json.dumps(document, default=str), encoding="utf-8")
        try:
            if create:
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    return False
            else:
                os.replace(temporary, path)
        finally:
            if temporary.exists():
                temporary.unlink()
        if self.chaos:
            self.chaos.step("after:" + label)
        return True

    def _get(self, part, doc_id):
        try:
            return json.loads(self._file(part, doc_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def save_run_record(self, run_id, document):
        self._put("run", _run_record_id(run_id), document, False)

    def create_run_record(self, run_id, document):
        return self._put("run", _run_record_id(run_id), document, True)

    def load_run_record(self, run_id):
        return self._get("run", _run_record_id(run_id))

    def delete_run_record(self, run_id):
        label = "store.delete " + run_id.split(":")[0]
        if self.chaos:
            self.chaos.step("before:" + label, write=True)
        self._file("run", _run_record_id(run_id)).unlink(missing_ok=True)
        if self.chaos:
            self.chaos.step("after:" + label)

    def load_run_records(self, *, kind=None, limit=50):
        short = kind is None and self.chaos and self.chaos.plan.get("short_list")  # the second page of the list answered 404
        documents = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((self.folder / "run").iterdir())
                     if not path.name.endswith(".tmp")]
        return _newest_run_records([] if short else documents, kind=kind, limit=limit)

    def save_evidence_archive_doc(self, doc_id, document):
        self._file("archive", _evidence_archive_id(doc_id)).write_text(json.dumps(document, default=str), encoding="utf-8")

    def load_evidence_archive_doc(self, doc_id):
        return self._get("archive", _evidence_archive_id(doc_id))

    def raw(self):
        """The same files without hooks: the owner's own tools and the checks."""
        return FileStore(self.folder)

    def edition_digest(self):
        """The edition's own documents: its archive, its day records and the stored halves of the listening pages."""
        parts = []
        for path in sorted((self.folder / "archive").iterdir()):
            parts.append((path.name, path.read_text(encoding="utf-8")))
        for record in self.load_run_records(limit=100000):
            if record.get("kind") in ("daily_run", "listen_half"):
                parts.append((record["run_id"], json.dumps(record, sort_keys=True)))
        return hashlib.sha256(json.dumps(sorted(parts)).encode()).hexdigest()


class Parts:
    """The candidates of the nights, one file each."""

    def __init__(self, folder):
        self.folder = folder
        folder.mkdir(exist_ok=True)

    def put(self, key, blob):
        temporary = self.folder / f".{os.getpid()}.{threading.get_ident()}"
        temporary.write_bytes(blob)
        os.replace(temporary, self.folder / quote(key, safe=""))

    def get(self, key):
        path = self.folder / quote(key, safe="")
        return path.read_bytes() if path.exists() else None

    def delete(self, key):
        (self.folder / quote(key, safe="")).unlink(missing_ok=True)

    def items(self):
        return {unquote(path.name): path.read_bytes() for path in sorted(self.folder.iterdir()) if not path.name.startswith(".")}


# The hooks: numbered steps, and the faults that wait for a step.


class Chaos:
    """Counts the steps of one start. At the planned number it kills its own process, or lets a take-down arrive."""

    def __init__(self, plan, store_dir):
        self.plan, self.n, self.lock, self.store_dir = plan, 0, threading.Lock(), store_dir
        self.writes = 0
        self.rng = random.Random(plan.get("seed", 0))

    def step(self, name, write=False):
        with self.lock:
            self.n += 1
            n = self.n
            if write:
                self.writes += 1
        if self.plan.get("trace"):
            with open(self.plan["trace"], "a", encoding="utf-8") as handle:
                handle.write(f"{n} {name}\n")
        if self.plan.get("jitter"):
            time.sleep(self.rng.random() * self.plan["jitter"])
        if write and self.plan.get("store_fail_at") == self.writes and name.startswith("before:"):
            self.plan["store_fail_at"] = None
            raise OSError("the store write failed once")
        if self.plan.get("take_down_at") == n:
            self.take_down()
        if self.plan.get("kill_at") == n:
            assert os.getpid() != PARENT_PID, "a kill is only ever for a child that the test started"
            os.kill(os.getpid(), signal.SIGKILL)

    def take_down(self):
        store = FileStore(self.store_dir)
        kind = self.plan.get("take_down_kind", "maker")
        day = self.plan["day"]
        if kind == "maker":
            withdrawn.take_down(store, f"withdrawn:t-{day}", {"kind": "music_withdrawn", "track": None, "maker": maker_of(day)})
        elif kind == "jamendo":
            withdrawn.take_down(store, "withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
        else:
            withdrawn.take_down(store, f"withdrawn:{day}", {"kind": "music_withdrawn", "date": day, "track": None, "maker": None})


def maker_of(day):
    return f"Maker {day}"


def track_base(day):
    return 1_000_000 + 10 * (date.fromisoformat(day) - date(2026, 12, 1)).days


def night_deps(day, chaos, plan, paid_log):
    """The three model calls, the title list and the music service for one night, with a new set of track ids each night."""
    base = track_base(day)
    tracks = [{"id": str(base + n), "title": f"Quiet Harbour {n - 1}", "maker_id": str(base + 500 + n), "seconds": 200,
               "licence_url": tcm.BY4} for n in range(1, 7)]
    store = tcm.Bytes()
    catalogue.save(store, catalogue.build(tracks, tcm.embed, model="m", revision="r"), date.fromisoformat(day))
    jamendo = tcm.FakeJamendo({track["id"]: tcm.live(track["id"], title=track["title"], maker_id=track["maker_id"],
                                                     maker=maker_of(day)) for track in tracks})
    made, _ = tcm.deps_for(store=store, jam=jamendo, day=day)
    made.candidate_store = Parts(Path(paid_log).parent / "parts")
    answer = made.raw_client.generate_content

    def generate_content(**kwargs):
        chaos.step("before:paid call")
        # The call has arrived at the model: it is paid from here on, whatever happens to the process.
        descriptor = os.open(paid_log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.write(descriptor, f"{day} {os.getpid()}\n".encode())
        os.fsync(descriptor)
        os.close(descriptor)
        if plan.get("model_sleep"):
            time.sleep(plan["model_sleep"])
        reply = answer(**kwargs)
        chaos.step("after:paid call")
        return reply

    made.raw_client.generate_content = generate_content
    return made


class Remote:
    """The bare repository, its place, and the moves that the faults make with it."""

    def __init__(self, base):
        self.path, self.away = base / "remote.git", base / "remote.away"

    def vanish(self):
        if self.path.exists() and not self.away.exists():
            os.rename(self.path, self.away)

    def back(self):
        if self.away.exists() and not self.path.exists():
            os.rename(self.away, self.path)


def git_runner(chaos, plan, remote, calls_log):
    """Stands in for subprocess.run inside the public step: counts, kills, refuses, loses answers, fills the disk, takes the remote away."""
    real, seen = subprocess.run, {"push": 0, "remote_ops": 0}
    full = {"left": plan.get("full_times", 0)}

    def run(command, **kwargs):
        verb = command[1] if len(command) > 1 else ""
        with open(calls_log, "a", encoding="utf-8") as handle:
            handle.write(verb + "\n")
        steps = verb in ("commit-tree", "push")
        if verb == plan.get("full") and full["left"]:
            full["left"] -= 1
            return subprocess.CompletedProcess(command, 128, b"", b"fatal: No space left on device")
        if verb in ("push", "fetch"):
            seen["remote_ops"] += 1
            if plan.get("down_at") and seen["remote_ops"] == plan["down_at"]:
                remote.vanish()
            if plan.get("down_ops") and seen["remote_ops"] == plan["down_at"] + plan["down_ops"]:
                remote.back()
        if verb == "push":
            seen["push"] += 1
            if seen["push"] <= plan.get("moves", 0):
                plan["move"]()
        if steps:
            chaos.step(f"before:git {verb}")
        result = real(command, **kwargs)
        if verb == "push" and plan.get("lose_at") == seen["push"] and result.returncode == 0:
            if plan.get("lose_mode") == "timeout":
                chaos.step("after:git push")
                raise subprocess.TimeoutExpired(command, 1)
            result = subprocess.CompletedProcess(command, 1, b"", b"the answer was lost")
        if steps:
            chaos.step(f"after:git {verb}")
        return result

    return run


def child(world, plan, work, out_path):
    """The whole job, as main() runs it, in this forked process. Never returns."""
    code = 0
    try:
        sys.stdout = open(out_path, "w", encoding="utf-8")
        socket.socket.connect = lambda *a, **k: (_ for _ in ()).throw(OSError("no network in these tests"))
        os.environ.update({cm.SWITCH: plan.get("soundtrack", "1"), "ZEITGEIST_LISTEN_PAGE": plan.get("listen", "1")})
        if plan.get("soundtrack") == "unset":
            os.environ.pop(cm.SWITCH)
        if plan.get("listen") == "unset":
            os.environ.pop("ZEITGEIST_LISTEN_PAGE")
        if plan.get("job_age") is not None:
            os.environ[cm.JOB_STARTED] = str(time.time() - plan["job_age"])
        chaos = Chaos(plan, world.store_dir)
        store = FileStore(world.store_dir, chaos)
        import src.state_store as state_store

        state_store.get_state_store = lambda repo_root=None: store
        cm.ROOT = work
        cm.make_right = functools.partial(public_state.make_right, run=git_runner(chaos, plan, world.remote, world.git_calls))
        cm.real_deps = lambda s: night_deps(plan["day"], chaos, plan, world.paid_log)
        cm.candidate_store = lambda s: Parts(world.base / "parts")
        cm.rebuild_catalogue = lambda s, t: "fresh"
        if plan.get("total_seconds"):
            cm.TOTAL_SECONDS, cm.MIN_NIGHT_SECONDS = plan["total_seconds"], 0.1
        if plan.get("full") == "page":
            handover._write = lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device"))
        if plan.get("go"):
            while not os.path.exists(plan["go"]):
                time.sleep(0.001)
        code = cm.main(["--date", plan["day"]])
        sys.stdout.flush()
    except BaseException as error:  # a fault of the harness, not of the job: the parent reads it
        Path(str(out_path) + ".err").write_text(f"{type(error).__name__}: {error}", encoding="utf-8")
        code = 97
    finally:
        os._exit(code)


# The world: a bare remote, the edition's own clone, the store, the logs; and starts of the job in child processes.


class Ended:
    def __init__(self, status, text, error):
        self.killed = os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL
        self.code = os.waitstatus_to_exitcode(status)
        self.line, self.error = text.strip(), error

    @property
    def reason(self):
        return self.line.split()[0].split("=")[1] if self.line.startswith("soundtrack=") else self.line


class World:
    def __init__(self, base, first_day=DAY):
        self.base, self.remote, self.clones, self.runs = Path(base), Remote(Path(base)), 0, 0
        self.paid_log, self.git_calls = self.base / "paid.log", self.base / "git.calls"
        self.store_dir, self.edition = self.base / "store", self.base / "edition"
        self.store = FileStore(self.store_dir)
        withdrawn.first_count(self.store)
        git("init", "--bare", "-b", "main", str(self.remote.path))
        git("clone", str(self.remote.path), str(self.edition), check=False)
        git("checkout", "-b", "main", cwd=self.edition)
        (self.edition / "README.md").write_text("the edition's readme\n", encoding="utf-8")
        (self.edition / "data").mkdir()
        (self.edition / "data/edition_state.json").write_text('{"n": 1}\n', encoding="utf-8")
        self.feed, self.nights = [], []
        self.commit_edition("the edition's first files", push=["-u", "origin", "main"])
        git("push", "origin", "HEAD:refs/heads/testing", cwd=self.edition)
        self.testing_head = self.head("testing")
        self.digest = None

    def commit_edition(self, message, push=("origin", "main")):
        git("add", "-A", cwd=self.edition)
        git("commit", "-m", message, cwd=self.edition)
        git("push", *push, cwd=self.edition)

    def head(self, branch="main"):
        return git("--git-dir", str(self.remote.path), "rev-parse", branch).stdout.decode().strip()

    def edition_out(self, day, index=0, half="good"):
        """The edition has gone out for this night: plates, manifest and feed in the repository, archive and half in the store."""
        git("pull", "--rebase", "origin", "main", cwd=self.edition, check=False)
        publication = hashlib.sha1(day.encode()).hexdigest()[:20]
        light, dark = (webp(f"#{(index * 7 + 40) % 256:02x}{(index * 13 + 90) % 256:02x}c0"),
                       webp(f"#{(index * 11 + 20) % 256:02x}10{(index * 5 + 60) % 256:02x}"))
        (self.edition / "assets").mkdir(exist_ok=True)
        (self.edition / "assets/daily_pulse_light.webp").write_bytes(light)
        (self.edition / "assets/daily_pulse_dark.webp").write_bytes(dark)
        (self.edition / "assets/pulse_manifest.json").write_text(json.dumps({
            "version": 1, "date": day, "publication_id": publication,
            "files": {"assets/daily_pulse_light.webp": hashlib.sha256(light).hexdigest(),
                      "assets/daily_pulse_dark.webp": hashlib.sha256(dark).hexdigest()}}), encoding="utf-8")
        entry = {**feed_entry(listen_records.night("S1_PLATE", day)), "publication_id": publication}
        self.feed.append(entry)
        (self.edition / "data/pulse_feed.json").write_text(json.dumps({"entries": self.feed}), encoding="utf-8")
        self.commit_edition(f"the edition of {day}")
        tcm.seed(self.store, day=day, word="Lantern")
        self.set_half(day, half, publication)
        self.nights.append(day)

    def set_half(self, day, how, publication=None):
        publication = publication or hashlib.sha1(day.encode()).hexdigest()[:20]
        saved = {"kind": "listen_half", "date": day, "publication_id": publication, "half": half_of(), "reason": None,
                 "written_at": "2026-12-19T12:00:00+00:00"}
        if how == "missing":
            self.store.delete_run_record(f"listen:{day}")
        else:
            changes = {"damaged half": {"half": {"template": "S1_PLATE"}}, "damaged kind": {"kind": "listen"},
                       "other night": {"date": (date.fromisoformat(day) - timedelta(1)).isoformat()},
                       "other edition": {"publication_id": "f" * 20}, "no half": {"half": None, "reason": "no_template"}}
            run_record.write_run_record(self.store, f"listen:{day}", {**saved, **changes.get(how, {})})
        self.digest = self.store.edition_digest()

    def clone(self):
        self.clones += 1
        path = self.base / f"work{self.clones}"
        git("clone", str(self.remote.path), str(path))
        return path

    def move_remote(self):
        """Somebody else pushes to the branch the job pushes to: the edition's own next commit."""
        git("pull", "--rebase", "origin", "main", cwd=self.edition, check=False)
        (self.edition / "data/edition_state.json").write_text(f'{{"n": {time.time_ns()}}}\n', encoding="utf-8")
        self.commit_edition("the edition moves on")

    def fork(self, plan, work, go=None):
        self.runs += 1
        out = self.base / f"out{self.runs}.txt"
        plan = {"day": DAY, "move": self.move_remote, "go": go, "job_age": 30, **plan}  # a job whose start is told
        pid = os.fork()
        if pid == 0:
            child(self, plan, work, out)
        return pid, out

    def wait(self, pid, out):
        deadline = time.time() + 120
        while True:
            done, status = os.waitpid(pid, os.WNOHANG)
            if done:
                break
            if time.time() > deadline:
                os.kill(pid, signal.SIGKILL)  # a child that this test started, by its id
                done, status = os.waitpid(pid, 0)
                break
            time.sleep(0.005)
        self.remote.back()
        text = Path(out).read_text(encoding="utf-8") if Path(out).exists() else ""
        error = Path(str(out) + ".err").read_text(encoding="utf-8") if Path(str(out) + ".err").exists() else ""
        assert not error, f"the harness failed in the child: {error}"
        return Ended(status, text, error)

    def start(self, work=None, **plan):
        """One start of the job in a child process, in a new clone of the remote unless a checkout is given."""
        return self.wait(*self.fork(plan, work or self.clone()))

    def start_together(self, plans):
        go = self.base / f"go{self.runs}"
        children = [self.fork(plan, self.clone(), go=str(go)) for plan in plans]
        go.write_text("go")
        return [self.wait(pid, out) for pid, out in children]

    def trace(self, **plan):
        path = self.base / f"trace{self.runs}.log"
        ended = self.start(trace=str(path), **plan)
        return ended, ([line.split(" ", 1)[1] for line in path.read_text().splitlines()] if path.exists() else [])

    # what the checks read

    def tree(self):
        out = git("--git-dir", str(self.remote.path), "ls-tree", "-r", "main").stdout.decode()
        return {line.split("\t")[1]: line.split()[2] for line in out.splitlines()}

    def blob(self, path):
        return git("--git-dir", str(self.remote.path), "cat-file", "-p", f"main:{path}").stdout

    def edition_tree(self):
        """What the edition itself has pushed: its own clone's files that the job does not own."""
        out = git("ls-tree", "-r", "HEAD", cwd=self.edition).stdout.decode()
        return {line.split("\t")[1]: line.split()[2] for line in out.splitlines() if not job_owned(line.split("\t")[1])}

    def paid(self, day=DAY):
        return sum(1 for line in (self.paid_log.read_text().splitlines() if self.paid_log.exists() else []) if line.startswith(day))

    def calls(self):
        return self.git_calls.read_text().splitlines() if self.git_calls.exists() else []


# The promises.


def public_view(world, day):
    tree = world.tree()
    names = [f"{PAGE_FOLDER}{day}.json", f"{PAGE_FOLDER}{day}.webp", f"{PAGE_FOLDER}{day}-dark.webp"]
    view = {"tree": tree, "files": [name for name in names if name in tree], "page": None, "piece": None, "recording": None}
    if all(name in tree for name in names):
        view["page"] = json.loads(world.blob(names[0]))
        view["plates"] = [hashlib.sha256(world.blob(names[1])).hexdigest(), hashlib.sha256(world.blob(names[2])).hexdigest()]
    for key, path in (("piece", PIECE), ("recording", RECORDING)):
        if path in tree:
            try:
                found = json.loads(world.blob(path))
            except ValueError:
                found = {"date": "unreadable"}
            view[key] = found if found.get("date") == day else None
    return view


def problems(world, day, *, listen=True, taken_down=False, whole=True, half=True, pay_limit=NIGHT_CALLS):
    """Every broken promise now, as (promise, text). whole: no start is under way, so the night must be one thing."""
    found = []
    paid = world.paid(day)
    if paid > pay_limit or paid * CALL_USD_FAKE > float(cm.limits.NIGHT_USD) + 1e-9:
        found.append(("1 pay", f"{paid} paid calls for one night"))
    view = public_view(world, day)
    tree = world.tree()
    if {path: sha for path, sha in tree.items() if not job_owned(path)} != world.edition_tree():
        found.append(("3 edition files", "a file of the edition changed on the remote"))
    if world.head("testing") != world.testing_head:
        found.append(("3 edition files", "another branch changed"))
    if world.store.raw().edition_digest() != world.digest:
        found.append(("3 edition files", "the edition's private records changed"))
    page, piece = view["page"], view["piece"]
    if taken_down:
        if page and page["piece"]:
            found.append(("2 taken down", "the listening page still names the piece"))
        if piece or view["recording"]:
            found.append(("2 taken down", "CODE FAULT 2: the record files still name the piece after a take-down"))
    if whole:
        if view["files"] and len(view["files"]) != 3:
            found.append(("4 no half night", f"the page has {len(view['files'])} of its three files"))
        if page:
            if page["date"] != day or [page["plates"]["light"], page["plates"]["dark"]] != view["plates"]:
                found.append(("4 no half night", "the page's record does not name its own plates"))
            if page["publication_id"] != hashlib.sha1(day.encode()).hexdigest()[:20]:
                found.append(("4 no half night", "the page is of another edition"))
            if page["piece"] and (piece != page["piece"] or not view["recording"]
                                  or view["recording"]["stream_url"] != page["recording"]["address"]
                                  or view["recording"]["seconds"] != page["recording"]["seconds"]):
                found.append(("4 no half night", "the page's piece is not the record files' piece"))
        if (piece or view["recording"]) and not taken_down and listen and half and not (page and page["piece"]):
            found.append(("4 no half night", "CODE FAULT 1: the record files name a piece that the page does not; a page without the piece stands beside the public piece"))
        if bool(piece) != bool(view["recording"]):
            found.append(("4 no half night", "one record file without the other"))
        if page and not listen_was_on(world):
            found.append(("5 switches off", "a page was written with the listening switch off"))
    return found


def listen_was_on(world):
    return not getattr(world, "listen_never", False)


def state(world, day, **kwargs):
    """good, silent or wrong; with the list of broken promises."""
    broken = problems(world, day, **kwargs)
    if broken:
        return "wrong", broken
    page = public_view(world, day)["page"]
    if kwargs.get("listen", True) and kwargs.get("half", True) and not page:
        return "silent", []
    return "good", []


def settle(world, day, label, promises=("1 pay", "3 edition files", "4 no half night"), **kwargs):
    """Count the case for each promise it checks, and fail with the broken ones named."""
    result, broken = state(world, day, **kwargs)
    for name in promises:
        TALLY[name][0] += 1
        if any(item[0] == name for item in broken):
            TALLY[name][1] += 1
    if kwargs.get("taken_down") and "2 taken down" not in promises:
        TALLY["2 taken down"][0] += 1
        TALLY["2 taken down"][1] += any(item[0] == "2 taken down" for item in broken)
    assert not broken, f"{label}: " + "; ".join(f"[{name}] {text}" for name, text in broken)
    return result


def next_starts_end_good(world, day, label, starts=2, **kwargs):
    """Promise 6: after the fault, plain starts in new clones end in a good state on their own."""
    result, plan = None, kwargs.pop("plan", {})
    for _ in range(starts):
        world.start(day=day, **plan)
        result = settle(world, day, f"{label}, after a next start", promises=("1 pay", "3 edition files", "4 no half night"),
                        **kwargs)
        if result == "good":
            break
    TALLY["6 next start good"][0] += 1
    TALLY["6 next start good"][1] += result != "good"
    assert result == "good", f"{label}: after {starts} plain starts the night is {result}"
    return result


# Steps of a clean night: frozen from a traced run, and asserted again below.
STEPS = ["before:store.create soundtrack",
         "after:store.create soundtrack",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:paid call",
         "after:paid call",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:paid call",
         "after:paid call",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:paid call",
         "after:paid call",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:store.save soundtrack",
         "after:store.save soundtrack",
         "before:git commit-tree",
         "after:git commit-tree",
         "before:git push",
         "after:git push",
         "before:store.save soundtrack_page",
         "after:store.save soundtrack_page"]


def fresh_world(tmp_path, **kwargs):
    world = World(tmp_path)
    world.edition_out(DAY, **kwargs)
    return world


def test_a_clean_night_has_exactly_the_frozen_steps(tmp_path):
    world = fresh_world(tmp_path)
    ended, steps = world.trace()
    assert ended.reason == "chosen" and world.paid() == 3
    assert state(world, DAY) == ("good", [])
    assert steps == STEPS


def label(step):
    return f"{step:02d} {STEPS[step - 1]}"


# The steps of the small set: the start, each kind of step once or twice, and every step from the last word on the piece to the end.
SMALL = (1, 2, 9, 10, 18, 19, 26, 31, 32, 33, 34, 35, 36, 37, 38)
NUMBERS = range(1, len(STEPS) + 1) if FULL else SMALL
WRITES = sum(1 for name in STEPS if name.startswith("before:store."))
SOME_WRITES = range(1, WRITES + 1) if FULL else (1, 4, 9, WRITES)
PAID_AFTER = [n for n in NUMBERS if STEPS[n - 1] == "after:paid call"]


# Kills: the job dies at each numbered step, and is started again.


@pytest.mark.parametrize("step", NUMBERS, ids=label)
def test_a_start_killed_at_each_step_leaves_no_second_payment_and_the_next_start_ends_good(step, tmp_path):
    world = fresh_world(tmp_path)
    assert world.start(kill_at=step).killed
    settle(world, DAY, f"killed at {label(step)}", whole=False)
    assert next_starts_end_good(world, DAY, f"killed at {label(step)}") == "good"
    head, paid = world.head(), world.paid()
    world.start()
    assert (world.head(), world.paid()) == (head, paid), "a start after a good night changed something"
    assert world.paid() <= NIGHT_CALLS


@pytest.mark.parametrize("step", [n for n in NUMBERS if STEPS[n - 1] in ("after:git commit-tree", "before:git push", "after:git push")],
                         ids=label)
def test_a_start_killed_around_the_push_and_started_again_in_the_same_checkout_stays_true(step, tmp_path):
    """Not how a job restarts (a new job has a new checkout); here to see what an unpushed commit does to the next start."""
    world = fresh_world(tmp_path)
    assert world.start(kill_at=step).killed
    for _ in range(2):
        world.start(work=world.base / "work1")
    result = settle(world, DAY, f"same checkout, killed at {label(step)}", promises=("1 pay", "3 edition files"), whole=False)
    assert result != "wrong"


# Second kill: the start that follows a kill dies too.


@pytest.mark.parametrize("first,second", [(9, 3), (10, 5), (18, 10), (26, 31), (32, 5), (33, 1), (34, 3), (35, 1), (36, 5), (38, 2)]
                         if FULL else [(10, 5), (26, 31), (34, 3)])
def test_two_starts_in_a_row_that_die_leave_a_night_that_the_third_ends_good(first, second, tmp_path):
    world = fresh_world(tmp_path)
    assert world.start(kill_at=first).killed
    world.start(kill_at=second)
    settle(world, DAY, "two kills", whole=False)
    assert next_starts_end_good(world, DAY, f"killed at {first}, then at {second}") == "good"


# Git faults.


@pytest.mark.parametrize("moves", [1, 2])
def test_a_push_that_is_refused_because_the_remote_moved_is_made_anew_on_the_new_commit_and_sent(moves, tmp_path):
    world = fresh_world(tmp_path)
    ended = world.start(moves=moves)
    assert ended.reason == "chosen"
    assert settle(world, DAY, f"remote moved before {moves} pushes") == "good"
    assert any(path == "data/edition_state.json" for path in world.tree()) and world.head() == world.head("main")


def test_a_remote_that_moves_before_every_push_costs_no_second_payment_and_the_next_start_ends_good(tmp_path):
    world = fresh_world(tmp_path)
    assert world.start(moves=99).reason == "publish_failed"
    settle(world, DAY, "remote moved before every push", whole=False)
    assert next_starts_end_good(world, DAY, "remote moved before every push", starts=1) == "good"


@pytest.mark.parametrize("mode", ["code", "timeout"])
def test_a_push_that_arrived_but_whose_answer_was_lost_is_not_sent_twice_and_the_night_is_good(mode, tmp_path):
    world = fresh_world(tmp_path)
    ended = world.start(lose_at=1, lose_mode=mode)
    assert ended.reason == "chosen"
    assert settle(world, DAY, f"answer lost by {mode}") == "good"
    log = git("--git-dir", str(world.remote.path), "log", "--format=%ae %s", "main").stdout.decode().splitlines()
    assert [line for line in log if not line.startswith("edition.invalid ")] == [f"{public_state.BOT_EMAIL} Put the night's music in its place"]


@pytest.mark.parametrize("down_ops", [2, 99], ids=["back in the run", "back after the run"])
@pytest.mark.parametrize("down_at", [1, 2, 3, 4, 5] if FULL else [1, 3, 5])
def test_a_remote_that_cannot_be_reached_and_is_back_later_costs_no_second_payment_and_ends_good(down_at, down_ops, tmp_path):
    world = fresh_world(tmp_path)
    world.start(down_at=down_at, down_ops=down_ops)
    settle(world, DAY, "remote away", whole=False)
    assert next_starts_end_good(world, DAY, f"remote away from call {down_at} for {down_ops}") == "good"


@pytest.mark.parametrize("times", [1, 99])
@pytest.mark.parametrize("what", ["page", "fetch", "read-tree", "hash-object", "update-index", "write-tree", "commit-tree"])
def test_a_full_disk_at_each_step_of_the_commit_leaves_no_half_change_no_second_payment_and_the_next_start_ends_good(what, times, tmp_path):
    world = fresh_world(tmp_path)
    ended, head = world.start(full=what, full_times=times), world.head()
    # A fault that passes is tried again in the same start; without room for the page the piece goes out, and the line says why.
    assert ended.reason == ("chosen" if times == 1 or what == "page" else "publish_failed")
    assert (" page=not_written" in ended.line) is (what == "page")
    assert ended.reason == "chosen" or "public=trouble:" in ended.line and len(git("log", "--format=%h", head, cwd=world.edition).stdout.split()) == 2
    settle(world, DAY, f"disk full at {what}", whole=False)
    assert next_starts_end_good(world, DAY, f"disk full at {what}", starts=1) == "good" and world.paid() == 3


@pytest.mark.parametrize("write", SOME_WRITES)
def test_a_store_write_that_fails_once_costs_no_second_payment_and_the_next_start_ends_good(write, tmp_path):
    world = fresh_world(tmp_path)
    world.start(store_fail_at=write)
    settle(world, DAY, f"store write {write} failed", whole=False)
    assert next_starts_end_good(world, DAY, f"store write {write} failed") == "good"


# The switches.


def store_bytes(world):
    return {path.name: path.read_bytes() for path in sorted((world.store_dir / "run").iterdir())}


@pytest.mark.parametrize("value", ["0", "unset", "true"])
def test_with_the_job_switch_off_nothing_is_written_called_or_pushed(value, tmp_path):
    world = fresh_world(tmp_path)
    before = (store_bytes(world), world.head(), world.tree())
    ended = world.start(soundtrack=value)
    ok = (ended.line == "" and store_bytes(world) == before[0] and world.head() == before[1] and world.paid() == 0
          and world.calls() == [])
    TALLY["5 switches off"][0] += 1
    TALLY["5 switches off"][1] += not ok
    assert ok, "the job switch is off and something happened"


@pytest.mark.parametrize("value", ["0", "unset", "true"])
def test_with_the_listening_switch_off_no_page_is_written_or_pushed_and_the_piece_still_goes(value, tmp_path):
    world = fresh_world(tmp_path)
    world.listen_never = True
    ended = world.start(listen=value)
    ok = (ended.reason == "chosen" and not any(path.startswith(PAGE_FOLDER) for path in world.tree())
          and "page=" not in world.store.raw().load_run_record(cm.page_note_id(DAY))["public"] and PIECE in world.tree())
    TALLY["5 switches off"][0] += 1
    TALLY["5 switches off"][1] += not ok
    assert ok
    settle(world, DAY, "listening switch off", listen=False)


def test_the_listening_switch_turned_on_later_gives_the_night_its_page_with_the_piece_and_pays_nothing(tmp_path):
    world = fresh_world(tmp_path)
    world.start(listen="0")
    assert next_starts_end_good(world, DAY, "off then on", starts=1) == "good"
    assert world.paid() == 3 and public_view(world, DAY)["page"]["piece"]


def test_the_listening_switch_turned_off_after_a_good_night_changes_nothing(tmp_path):
    world = fresh_world(tmp_path)
    world.start()
    before = (store_bytes(world), world.head(), world.paid(), world.calls().count("push"))
    world.start(listen="0")
    ok = (store_bytes(world), world.head(), world.paid(), world.calls().count("push")) == before
    TALLY["5 switches off"][0] += 1
    TALLY["5 switches off"][1] += not ok
    assert ok
    assert settle(world, DAY, "on then off") == "good"


# A take-down at every step. One run for each kind and step; two tests read it.

KINDS = ("maker", "jamendo", "night")
CACHE = {}


def names_left(world):
    """Where the private records still name the music of the night after a take-down. A night whose start still runs is left alone."""
    record = world.store.raw().load_run_record(cm.run_id(DAY)) or {}
    part = parts.whole(Parts(world.base / "parts")).get(cm.run_id(DAY), {"rows": []})
    chosen = [row for row in part["rows"] if row["got"] == "chosen"]
    return [("2 taken down", "the private record still names the piece")] if record.get("piece") or record.get("track_id") or chosen else []


def take_down_run(kind, step, factory):
    if (kind, step) not in CACHE:
        world = fresh_world(factory.mktemp("take_down"))
        world.start(take_down_at=step, take_down_kind=kind)
        after_run = state(world, DAY, taken_down=True, whole=False)[1]
        world.start()
        after_next = state(world, DAY, taken_down=True)[1] + names_left(world)
        CACHE[kind, step] = (after_run, after_next, world.paid())
    return CACHE[kind, step]


def count_two(name, broken):
    TALLY["2 taken down"][0] += 1
    TALLY["2 taken down"][1] += bool(broken)


@pytest.mark.parametrize("step", NUMBERS, ids=label)
@pytest.mark.parametrize("kind", KINDS)
def test_a_page_never_names_a_piece_after_a_start_that_follows_the_take_down(kind, step, tmp_path_factory):
    after_run, after_next, paid = take_down_run(kind, step, tmp_path_factory)
    broken = [item for item in after_next if "page" in item[1] or item[0] != "2 taken down"]
    count_two("page", broken)
    assert paid <= NIGHT_CALLS and not broken, f"{kind} taken down at {label(step)}: {broken}"


# The step reads the take-downs once more after its last push, so one that came at any step up to then is answered by the same start.
UP_TO_THE_PUSH = [n for n in NUMBERS if n <= STEPS.index("after:git push") + 1]


@pytest.mark.parametrize("step", UP_TO_THE_PUSH, ids=label)
@pytest.mark.parametrize("kind", KINDS)
def test_nothing_public_names_a_piece_when_the_run_that_saw_the_take_down_has_ended(kind, step, tmp_path_factory):
    after_run, after_next, paid = take_down_run(kind, step, tmp_path_factory)
    broken = after_run
    count_two("page", broken)
    assert not broken, f"{kind} taken down at {label(step)}: {broken}"


@pytest.mark.parametrize("step", NUMBERS, ids=label)
@pytest.mark.parametrize("kind", KINDS)
def test_the_record_files_never_name_a_piece_after_a_start_that_follows_the_take_down(kind, step, tmp_path_factory):
    after_run, after_next, paid = take_down_run(kind, step, tmp_path_factory)
    broken = [item for item in after_next if "record files" in item[1]]
    count_two("files", broken)
    assert not broken, f"{kind} taken down at {label(step)}: {broken}"


# A take-down after a good night, and the faults that hit the step while it answers it. The old word stays until it is answered.


def test_a_list_that_comes_back_short_changes_nothing_says_so_and_the_next_whole_list_is_answered(tmp_path):
    world = fresh_world(tmp_path)
    world.start()
    Chaos({"day": DAY}, world.store_dir).take_down()
    head = world.head()
    ended = world.start(short_list=True)
    assert "trouble:take_downs_missing" in ended.line and world.head() == head and world.paid() == 3
    world.start()
    assert state(world, DAY, taken_down=True) == ("good", [])


@pytest.mark.parametrize("fault", [{"soundtrack": "1", "listen": "0"}, {"job_age": 700}, {"moves": 2}, {"lose_at": 1}, {"full": "commit-tree", "full_times": 2}],
                         ids=lambda fault: next(iter(fault)))
def test_a_late_take_down_is_answered_by_a_start_with_this_fault(fault, tmp_path):
    world = fresh_world(tmp_path)
    world.start()
    Chaos({"day": DAY}, world.store_dir).take_down()
    world.start(**fault)
    assert state(world, DAY, taken_down=True) == ("good", []) and world.paid() == 3


def test_two_starts_at_once_answer_a_late_take_down_in_one_commit(tmp_path):
    world = fresh_world(tmp_path)
    world.start()
    Chaos({"day": DAY}, world.store_dir).take_down()
    ended = world.start_together([{"seed": 1, "jitter": 0.004}, {"seed": 2, "jitter": 0.002}])
    assert all("music_public=main_clean" in end.line for end in ended) and state(world, DAY, taken_down=True) == ("good", [])
    log = git("--git-dir", str(world.remote.path), "log", "--format=%s", "main").stdout.decode().splitlines()
    assert log.count("Take the music out that was taken down") == 1


def test_one_old_page_that_cannot_be_read_does_not_hold_up_a_take_down(tmp_path):
    world = fresh_world(tmp_path)
    (world.edition / PAGE_FOLDER).mkdir(parents=True)
    (world.edition / PAGE_FOLDER / "2026-12-01.json").write_text("{", encoding="utf-8")
    world.commit_edition("a page that cannot be read")
    world.start()
    Chaos({"day": DAY}, world.store_dir).take_down()
    assert "trouble:file_unreadable" in world.start().line
    assert state(world, DAY, taken_down=True) == ("good", [])


def test_a_commit_of_somebody_else_in_the_checkout_is_neither_sent_nor_lost(tmp_path):
    world = fresh_world(tmp_path)
    work = world.clone()
    (work / "README.md").write_text("waiting", encoding="utf-8")
    git("commit", "-qam", "waiting", cwd=work)
    waiting = git("rev-parse", "HEAD", cwd=work).stdout
    assert world.start(work=work).reason == "chosen" and settle(world, DAY, "a waiting commit") == "good"
    assert git("rev-parse", "HEAD", cwd=work).stdout == waiting and (work / "README.md").read_text() == "waiting"
    assert "waiting" not in git("--git-dir", str(world.remote.path), "log", "--format=%s", "main").stdout.decode().splitlines()


# CODE FAULT 1: a checkout that is older than the piece's push gives the night a page without the piece, which then stands.
# Two starts at the same time make it by chance (the test below fails on some rounds); this one makes it every time.


def test_a_start_in_a_checkout_older_than_the_piece_push_never_leaves_a_page_without_the_piece_beside_the_public_piece(tmp_path):
    world = fresh_world(tmp_path)
    older = world.clone()
    assert world.start(kill_at=STEPS.index("after:git push") + 1).killed
    world.start(work=older)
    world.start()
    world.start()
    settle(world, DAY, "a checkout older than the piece's push")


# Two starts at once, a late start, a night with a clock that runs out.


@pytest.mark.parametrize("round_", range(12) if FULL else range(2))
def test_two_starts_at_the_same_time_pay_one_night_once_and_leave_one_good_night(round_, tmp_path):
    world = fresh_world(tmp_path)
    plans = [{"seed": round_, "jitter": 0.004 * (round_ % 4)}, {"seed": 100 + round_, "jitter": 0.004 * (round_ % 3)}]
    world.start_together(plans)
    settle(world, DAY, f"two at once, round {round_}", whole=False)
    assert next_starts_end_good(world, DAY, f"two at once, round {round_}") == "good"


# With the listening switch on the night needs 320 seconds after the choice, a minute of margin and what the setup took (180 when
# the start is not told): a night starts only when 120 of the 900 seconds are left for its calls. A job as old as its limit starts none.
@pytest.mark.parametrize("age,expected", [(None, "chosen"), (60, "chosen"), (380, "chosen"), (410, "no_time"), (600, "no_time"),
                                         (890, "no_time"), (1000, "no_time")], ids=lambda value: str(value))
def test_a_start_late_in_the_job_is_refused_before_it_pays_and_so_is_one_that_is_past_the_limit(age, expected, tmp_path):
    world = fresh_world(tmp_path)
    ended = world.start(job_age=age)
    assert ended.reason == expected
    if expected == "no_time":
        ok = world.paid() == 0 and not {"commit-tree", "push"} & set(world.calls()) and not store_bytes(world).keys() - {
            name for name in store_bytes(world) if name.startswith(("daily_run", "listen", "withdrawn_count"))}
        assert ok, "a start with no time paid, wrote or pushed"
    settle(world, DAY, f"job age {age}", whole=False)
    assert next_starts_end_good(world, DAY, f"job age {age}") == "good"


def test_a_night_whose_time_runs_out_in_the_calls_ends_as_timeout_pays_at_most_once_over_and_the_next_start_ends_good(tmp_path):
    world = fresh_world(tmp_path)
    ended = world.start(total_seconds=0.5, model_sleep=0.4)
    assert ended.reason == "timeout"
    settle(world, DAY, "time ran out", whole=False)
    assert next_starts_end_good(world, DAY, "time ran out") == "good"


# A half record that is missing, damaged or of another night.

HALVES = ("missing", "damaged half", "damaged kind", "other night", "other edition", "no half")
NIGHT_RECORDS = {
    "the night's own record is damaged": {"junk": 1},
    "the night's own record is of another night": {"kind": "soundtrack", "date": "2026-12-18", "reason": "chosen", "held_usd": []},
    "the night's own record only says started": {"kind": "soundtrack", "date": DAY, "reason": "started", "held_usd": []},
}


@pytest.mark.parametrize("how", HALVES)
def test_an_edition_half_that_is_missing_damaged_or_of_another_night_gives_no_page_no_false_page_and_one_payment(how, tmp_path):
    world = fresh_world(tmp_path, half=how)
    world.start()
    world.start()
    result = settle(world, DAY, f"half: {how}", half=False)
    assert result == "good" and not public_view(world, DAY)["page"] and world.paid() == 3
    world.set_half(DAY, "good")
    assert next_starts_end_good(world, DAY, f"half: {how}, then mended", starts=1) == "good"
    assert world.paid() == 3


@pytest.mark.parametrize("how", list(NIGHT_RECORDS))
def test_a_night_record_that_is_damaged_or_not_of_this_night_pays_nothing_and_the_page_comes(how, tmp_path):
    world = fresh_world(tmp_path)
    world.store.save_run_record(cm.run_id(DAY), NIGHT_RECORDS[how])
    world.digest = world.store.edition_digest()
    assert next_starts_end_good(world, DAY, how, starts=2) == "good"
    assert world.paid() == 0


# 60 nights in a row, one random fault each (SEED above), on one remote and one store that live for all of them.

MENU = ("none", "kill", "kill twice", "remote moved", "answer lost", "remote away", "disk write", "store write", "switch flipped",
        "take down", "two at once", "late start", "edition half")
FIRST_DAY = date(2026, 12, 19)
SOAK = {"control": [], "faulty": []}


def a_night(world, index, rng, fault):
    """One night with its fault. Returns the record of the night: its fault, its end state and its broken promises."""
    day = (FIRST_DAY + timedelta(index)).isoformat()
    half = rng.choice(HALVES) if fault == "edition half" else "good"
    world.edition_out(day, index, half=half)
    taken = fault == "take down"
    plans, detail = [{}], ""
    if fault == "kill":
        plans, detail = [{"kill_at": rng.randint(1, len(STEPS))}], "kill"
    elif fault == "kill twice":
        plans = [{"kill_at": rng.randint(1, len(STEPS))}, {"kill_at": rng.randint(1, len(STEPS))}]
    elif fault == "remote moved":
        plans = [{"moves": rng.choice([1, 2, 99])}]
    elif fault == "answer lost":
        plans = [{"lose_at": 1, "lose_mode": rng.choice(["code", "timeout"])}]
    elif fault == "remote away":
        plans = [{"down_at": rng.randint(1, 5), "down_ops": rng.choice([2, 99])}]
    elif fault == "disk write":
        plans = [{"full": rng.choice(["page", "hash-object", "write-tree", "commit-tree"]), "full_times": rng.choice([1, 99])}]
    elif fault == "store write":
        plans = [{"store_fail_at": rng.randint(1, WRITES)}]
    elif fault == "switch flipped":
        plans = [{"listen": "0"}]
    elif fault == "take down":
        plans = [{"take_down_at": rng.randint(1, len(STEPS)), "take_down_kind": rng.choice(KINDS)}]
    elif fault == "late start":
        plans = [{"job_age": 890}]
    detail = json.dumps(plans, sort_keys=True)
    if fault == "two at once":
        world.start_together([{"seed": index, "jitter": 0.004}, {"seed": index + 500, "jitter": 0.002}])
    else:
        for plan in plans:
            world.start(day=day, **plan)
    kwargs = {"taken_down": taken, "half": half == "good", "listen": True}
    end, broken = state(world, day, whole=True, **kwargs)
    for _ in range(2):
        if end == "good":
            break
        world.start(day=day)
        end, broken = state(world, day, whole=True, **kwargs)
    if taken:
        withdrawn.undo(world.store.raw(), "withdrawn:all-jamendo", by="the owner")  # the owner takes this one back, so that later nights have music
    page = public_view(world, day)["page"]
    return {"night": index, "day": day, "fault": fault, "plan": detail, "end": end,
            "music": bool(page and page["piece"]), "paid": world.paid(day), "broken": [list(item) for item in broken]}


@whole_run_only
def test_sixty_quiet_nights_in_a_row_are_sixty_good_nights_with_music_so_the_fixture_is_not_the_cause(tmp_path):
    world, rng = World(tmp_path), random.Random(SEED)
    for index in range(60):
        record = a_night(world, index, rng, "none")
        SOAK["control"].append(record)
    bad = [record for record in SOAK["control"] if record["end"] != "good" or not record["music"] or record["paid"] != 3]
    assert not bad, f"{len(bad)} of 60 quiet nights were not good with music: {bad[:2]}"


@whole_run_only
def test_sixty_nights_in_a_row_with_a_random_fault_each_and_the_count_of_good_silent_and_wrong_nights(tmp_path):
    world, rng = World(tmp_path), random.Random(SEED)
    for index in range(60):
        SOAK["faulty"].append(a_night(world, index, rng, rng.choice(MENU)))
    counts = {name: sum(1 for record in SOAK["faulty"] if record["end"] == name) for name in ("good", "silent", "wrong")}
    print("SOAK", counts)
    wrong = [(record["night"], record["fault"], record["broken"]) for record in SOAK["faulty"] if record["end"] == "wrong"]
    assert counts["wrong"] == 0, f"{counts}; wrong nights: {wrong}"


def test_zz_the_table_of_promises_is_written(tmp_path_factory):
    table = {name: {"cases": cases, "broken": broken} for name, (cases, broken) in TALLY.items()}
    for record in SOAK["faulty"]:
        for item in record["broken"]:
            table.setdefault("soak", []).append([record["night"], record["fault"], item[0]])
    summary = {"promises": table, "soak": SOAK, "steps": STEPS}
    target = os.environ.get("RELIABILITY_TALLY")
    if target:
        Path(target).write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print("TALLY", json.dumps({name: value for name, value in table.items() if name != "soak"}))
