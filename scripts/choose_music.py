#!/usr/bin/env python3
"""The night's music choice, run after the edition is public. It exits 0 in every case and prints one line.

Off unless ZEITGEIST_SOUNDTRACK is 1. It reads the edition's posts from the private evidence archive, makes three
model calls through the spend guard and its own limits (src/sound/limits.py), checks the chosen track on Jamendo,
and only for a piece writes data/soundtrack.json and data/soundtrack_recording.json, then pushes those files and any
the join names. It never changes a file or a state of the edition; its only writes are its own run record, the
public files and its own push.

The private record soundtrack:<date> is saved as "started" before any call and holds every hold before its call.
The public line is: soundtrack=<reason> calls=<n> held=<usd> seconds=<n>. It never holds text from a post or a reply.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from contextlib import redirect_stderr
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.sound import catalogue, checks, choice, handover, limits
from src.sound import jamendo as jamendo_api
from src.zeitgeist import evidence_archive, run_record
from src.zeitgeist.own_group import ClosableStore, run_with_budget
from src.zeitgeist.soundtrack import SCHEMA_VERSION, validate_piece
from src.zeitgeist.spend_guard import guard_genai_client

SWITCH = "ZEITGEIST_SOUNDTRACK"
KIND = "soundtrack"
RECORD_LIMIT = 500
# Steps 1 to 7 together; the push has its own limit.
TOTAL_SECONDS = 300
PUSH_SECONDS = 60
REMOTE_CHECK_SECONDS = 20
REQUEST_SECONDS = 60
PIECE_PATH = "data/soundtrack.json"
RECORDING_PATH = "data/soundtrack_recording.json"
MAX_JOINED_FILES = 3
LINE = "soundtrack=%s calls=%d held=%s seconds=%d"
# Reasons that leave no record: the night was not attempted.
LOG_ONLY = ("no_new_edition", "already_tried", "withdrawn", "source_withdrawn")
WITHDRAWN_KIND = "music_withdrawn"
# The private record that takes every Jamendo track out of use; written by withdraw_music.py.
JAMENDO_WITHDRAWN = "withdrawn:all-jamendo"
LICENCE_NAMES = {url: name for name, url in (("CC BY 3.0", "https://creativecommons.org/licenses/by/3.0/"),
                                            ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"))}
NEW_YORK = ZoneInfo("America/New_York")


def run_id(day: str) -> str:
    return f"{KIND}:{day}"


# the edition and its posts


@dataclass(frozen=True)
class Edition:
    word: str
    phrase: str
    posts: List[str]
    run_id: str = ""


def _archive_parts(store: Any, meta_id: str) -> Dict[str, List[Any]]:
    """The night's archived parts, read back from the meta document and its chunks."""
    meta = store.load_evidence_archive_doc(meta_id)
    documents = {meta_id: meta}
    for chunk_id in meta["chunk_ids"]:
        documents[chunk_id] = store.load_evidence_archive_doc(chunk_id)
        if documents[chunk_id] is None:
            raise ValueError("a chunk is missing")
    return evidence_archive.assemble(documents, meta_id)


def _group_of(chosen: Any, links: Any) -> Any:
    """The chosen id, or for a link the first of its member groups, as the day's record lists them."""
    for link in links if isinstance(links, list) else ():
        if isinstance(link, dict) and link.get("link_id") == chosen and link.get("member_ids"):
            return link["member_ids"][0]
    return chosen


def read_edition(store: Any, day: str) -> Edition:
    """The day's published word, its phrase and the posts of the group it was made from.

    The newest daily_run record of the date names the archive; its published part holds the word. Same reading as
    the replay of past nights does.
    """
    daily = [r for r in store.load_run_records(kind="daily_run", limit=RECORD_LIMIT)
             if str(r.get("date") or "")[:10] == day and r.get("run_id")]
    if not daily:
        raise choice.Stop("no_new_edition")
    try:
        parts = _archive_parts(store, f"{day}:{daily[0]['run_id']}")
        entry = parts["published"][0]["entry"]
        word, phrase = entry["word"], entry["gloss"]
        commission = next((c for c in parts["commissions"] if str(c.get("word", "")).casefold() == word.casefold()),
                          parts["commissions"][0])
        group_id = _group_of(commission.get("selected_cluster_id"), daily[0].get("links"))
        group = next(g for g in parts["groups"] if g["cluster_id"] == group_id)
        rows = {row["url_hash"]: row for row in parts["intake_rows"]}
        posts = []
        for url_hash in group["item_hashes"]:
            row = rows.get(url_hash)
            if row:
                title = (row.get("title") or "").strip()
                body = (row.get("summary_clean") or row.get("summary") or "").strip()
                posts.append(title if body in ("", title) else f"{title}\n{body}")
        if not isinstance(word, str) or not word.strip() or not isinstance(phrase, str):
            raise ValueError("no word")
    except Exception:
        raise choice.Stop("archive_missing") from None
    return Edition(word, phrase, posts, str(daily[0]["run_id"]))


# the night


@dataclass
class Deps:
    """Everything outside: built only after the night's record is saved, so a failure is recorded."""

    raw_client: Any
    base_guard: Any
    catalogue_store: Any
    embed: Callable[[List[str]], Any]
    model: str
    revision: str
    jamendo: Any
    join: Callable[[str], Any]
    clock: Callable[[], float] = time.monotonic


class Remembering:
    """Jamendo as the check sees it, keeping each live track so the piece can be written from it."""

    def __init__(self, jamendo: Any) -> None:
        self._jamendo = jamendo
        self.live: Dict[str, Any] = {}

    def live_track(self, track_id: str) -> Any:
        self.live[str(track_id)] = self._jamendo.live_track(track_id)
        return self.live[str(track_id)]

    def stream_ok(self, track_id: str) -> bool:
        return self._jamendo.stream_ok(track_id)

    def facts(self, track: Any) -> Any:
        """What the source says about a track that was checked, as it was read."""
        return (self.live.get(str(track["id"])) or {}).get("facts")


class Run:
    """The night's private record: every save writes the whole record and raises if it was not kept."""

    def __init__(self, day: str, store: Any) -> None:
        self.day, self.store = day, store
        self.record: Dict[str, Any] = {}
        self.created = False
        self.night: Optional[limits.NightGuard] = None

    def start(self, fields: Any) -> bool:
        """Make the record with a create-only write; False when one is already there. Raises if it was not kept."""
        self.record.update(fields)
        made = run_record.create_run_record(self.store, run_id(self.day), self.record)
        if made is None:
            raise OSError("record not stored")
        self.created = made
        return made

    def save(self, fields: Any) -> None:
        self.record.update(fields)
        if not run_record.write_run_record(self.store, run_id(self.day), self.record):
            raise OSError("record not stored")


@dataclass
class Decision:
    reason: str
    edition: Optional[Edition] = None
    live: Any = None
    join: Optional[Callable[[str], Any]] = None


def _retryable(record: Dict[str, Any]) -> bool:
    """A night that ended on the model files before any call: no hold, no money spent."""
    return record.get("reason") == "model_files" and not record.get("held_usd")


def decide(run: Run, make_deps: Callable[[], Deps]) -> Decision:
    """Steps 1 to 7. Raises choice.Stop for a night that ends before the three calls."""
    day = run.day
    earlier = run.store.load_run_record(run_id(day))
    if earlier is not None and not _retryable(earlier):
        raise choice.Stop("already_tried")
    if run.store.load_run_record(f"withdrawn:{day}") is not None:
        raise choice.Stop("withdrawn")
    if run.store.load_run_record(JAMENDO_WITHDRAWN) is not None:
        raise choice.Stop("source_withdrawn")
    edition = read_edition(run.store, day)
    history = run.store.load_run_records(kind=KIND, limit=RECORD_LIMIT)
    try:
        room = limits.month_room(history, day)
    except limits.LimitRefused as error:
        raise choice.Stop(error.reason) from None
    if room < sum(limits.CALL_USD, Decimal("0")):
        # Start no night that cannot finish: a call sent and then refused is money spent for nothing.
        raise choice.Stop("month_limit")
    if earlier is not None:
        # The record only says the model files were wrong: nothing was paid, so the night may start again.
        run.store.delete_run_record(run_id(day))
    if not run.start({"record_schema": 1, "kind": KIND, "date": day, "reason": "started", "held_usd": [],
                      "written_at": datetime.now(timezone.utc).isoformat()}):
        raise choice.Stop("already_tried")
    deps = make_deps()
    try:
        made = catalogue.load(deps.catalogue_store, today=date.fromisoformat(day), model=deps.model,
                              revision=deps.revision)
    except catalogue.CatalogueError as error:
        raise choice.Stop(error.reason) from None
    run.save({"catalogue": f"{made.model} {made.revision}"})
    night = run.night = limits.NightGuard(deps.base_guard, lambda holds: run.save({"held_usd": holds}), room)
    client = guard_genai_client(deps.raw_client, night, request_timeout_seconds=REQUEST_SECONDS)
    used_tracks, used_makers = checks.recently_used(history, date.fromisoformat(day))
    taken_down = checks.withdrawn_marks(run.store.load_run_records(kind=WITHDRAWN_KIND, limit=RECORD_LIMIT))
    seen = Remembering(deps.jamendo)
    outcome = choice.choose(
        edition.posts, edition.word, edition.phrase, client=client,
        nearest=lambda unsaid, phrase: catalogue.nearest_titles(made, deps.embed, unsaid, phrase),
        check_track=lambda track: checks.judge_track(track, seen, used_tracks, used_makers, taken_down),
        clock=deps.clock, write_record=run.save, describe=seen.facts)
    if outcome.detail:
        run.save({"error_class": outcome.detail})
    reason = outcome.reason
    if not night.clean():
        run.save({"tell_owner": True})
        reason = "ledger_not_clean"
    live = seen.live.get(str(outcome.track["id"])) if reason == "chosen" else None
    return Decision(reason, edition, live, deps.join)


# the public files


def build_files(day: str, edition: Edition, live: Dict[str, Any]) -> Tuple[dict, dict]:
    """The piece and the recording facts, the piece through the checks of src/zeitgeist/soundtrack.py."""
    piece = validate_piece({
        "schema_version": SCHEMA_VERSION, "date": day, "word": edition.word, "title": catalogue.shown_title(live),
        "credit": "by", "maker": live["maker"], "licence": LICENCE_NAMES[live["licence_url"]],
        "licence_url": live["licence_url"], "source": "Jamendo", "url": live["url"]})
    loudness = live["loudness"]
    if not (isinstance(loudness, list) and len(loudness) == jamendo_api.LOUDNESS_VALUES
            and all(type(value) is int and 0 <= value <= 100 for value in loudness)):
        raise ValueError("loudness must be 120 whole numbers from 0 to 100")
    recording = {"schema_version": 1, "date": day, "url": piece["url"],
                 "stream_url": live["stream_url"], "seconds": live["seconds"], "loudness": loudness}
    return piece, recording


def _public_path(root: Path, path: Any) -> Optional[str]:
    """A file the join named, if it is a plain relative path under data/ that exists."""
    if not isinstance(path, str) or not path.startswith("data/") or ".." in Path(path).parts:
        return None
    return path if (root / path).is_file() else None


def _write(root: Path, path: str, content: dict) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def push_files(root: Path, paths: Sequence[str], message: str, *, run: Callable = subprocess.run,
               clock: Callable[[], float] = time.monotonic, seconds: float = PUSH_SECONDS, attempts: int = 3) -> bool:
    """Commit exactly these files and push, rebasing once more on a rejection. Not the edition's own push.

    That one marks the edition's state for repair when it fails, which a music push must never do.
    """
    deadline = clock() + seconds

    def git(*args: str) -> bool:
        left = deadline - clock()
        if left <= 0:
            raise subprocess.TimeoutExpired("git", seconds)
        return run(["git", *args], cwd=str(root), capture_output=True, timeout=left).returncode == 0

    def on_remote() -> bool:
        """Whether our commit is in the remote branch: a push can be taken and its answer still come late.

        The branch is fetched first, and it may have moved on since, so the test is "is an ancestor", not "is equal".
        """
        def ran(*args: str) -> Any:
            return run(["git", *args], cwd=str(root), capture_output=True, timeout=REMOTE_CHECK_SECONDS)

        try:
            out = ran("rev-parse", "--abbrev-ref", "HEAD").stdout
            branch = (out.decode() if isinstance(out, bytes) else str(out or "")).strip()
            return (bool(branch) and ran("fetch", "origin", branch).returncode == 0
                    and ran("merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD").returncode == 0)
        except (subprocess.TimeoutExpired, OSError):
            return False

    try:
        git("config", "user.name", "github-actions[bot]")
        git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
        # A plain push also sends any commit made before ours, so none may wait to be pushed.
        if not git("merge-base", "--is-ancestor", "HEAD", "@{u}"):
            return False
        if not git("add", "--", *paths):
            return False
        if git("diff", "--cached", "--quiet", "--", *paths):
            return True
        if not git("commit", "-m", message, "--", *paths):
            return False
    except (subprocess.TimeoutExpired, OSError):
        return False
    try:
        for _ in range(attempts):
            if git("push"):
                return True
            if not git("pull", "--rebase", "--autostash"):
                git("rebase", "--abort")
                break
    except (subprocess.TimeoutExpired, OSError):
        pass
    return on_remote()


def publish(root: Path, day: str, decision: Decision, run: Run, push: Callable[..., bool]) -> str:
    """Write the two files for a piece, ask the join for more, push; the reason the night ends with."""
    piece, recording = build_files(day, decision.edition, decision.live)
    _write(root, PIECE_PATH, piece)
    _write(root, RECORDING_PATH, recording)
    joined: List[str] = []
    try:
        answer = decision.join(day)
        if isinstance(answer, (list, tuple)):
            joined = [p for p in (_public_path(root, item) for item in answer[:MAX_JOINED_FILES]) if p]
            run.record["join"] = f"{len(joined)} files"
        else:
            run.record["join"] = str(answer)[:40] if isinstance(answer, str) else "no_files"
    except Exception as error:
        run.record["join"] = f"join_failed {type(error).__name__}"
    return "chosen" if push(root, [PIECE_PATH, RECORDING_PATH, *joined], f"Add the music for {day}") else "publish_failed"


# the whole night


def _unchanged(store: Any, day: str, edition: Edition) -> bool:
    """Whether the day's published word and run are still what the choice started from."""
    try:
        now = read_edition(store, day)
    except Exception:
        return False
    return (now.word, now.run_id) == (edition.word, edition.run_id)


def run_night(day: str, store: Any, make_deps: Callable[[], Deps], *, root: Path = ROOT,
              push: Callable[..., bool] = push_files, clock: Callable[[], float] = time.monotonic,
              total_seconds: float = TOTAL_SECONDS) -> str:
    """Run the night and return its public line. Never raises."""
    started = clock()
    closable = ClosableStore(store)
    run = Run(day, closable)
    box: Dict[str, Any] = {}

    def work() -> None:
        try:
            box["decision"] = decide(run, make_deps)
        except choice.Stop as stop:
            box["reason"] = stop.reason
        except BaseException as error:
            box["reason"], box["error_class"] = "error", type(error).__name__

    shown = sys.stdout, sys.stderr
    finished = False
    logging.disable(logging.CRITICAL)
    sys.stdout, sys.stderr = StringIO(), StringIO()
    try:
        finished = run_with_budget(work, total_seconds, name="soundtrack")
        closable.close()
        decision = box.get("decision")
        reason = "timeout" if not finished else decision.reason if decision else box["reason"]
        if reason == "chosen":
            try:
                reason = publish(root, day, decision, run, push) if _unchanged(store, day, decision.edition) \
                    else "stale_edition"
            except Exception as error:
                reason, box["error_class"] = "error", type(error).__name__
    finally:
        # After a timeout the worker is still running and may print or log: the output stays off until the program
        # ends, and main prints the line to the stream it saved.
        if finished:
            sys.stdout, sys.stderr = shown
            logging.disable(logging.NOTSET)
    held = sum(run.night.held, Decimal("0")) if run.night else Decimal("0")
    calls = len(run.night.held) if run.night else 0
    seconds = int(clock() - started)
    if reason not in LOG_ONLY:
        extra = {"error_class": box["error_class"]} if "error_class" in box else {}
        final = {"held_usd": [], **run.record, "record_schema": 1, "kind": KIND, "date": day, "reason": reason,
                 "calls": calls, "seconds_total": seconds, "written_at": datetime.now(timezone.utc).isoformat(), **extra}
        # Only the start that made the record may replace it; any other leaves a record that is there alone.
        if run.created:
            run_record.write_run_record(store, run_id(day), final)
        else:
            run_record.create_run_record(store, run_id(day), final)
    return LINE % (reason, calls, f"{held:.5f}", seconds)


def join_for(store: Any, root: Path) -> Callable[[str], Any]:
    """The listening page's join, for this store and checkout: the night's date in, the files written (or a reason) out."""
    return lambda day: handover.join(day, store, root)


def real_deps(store: Any, root: Path = ROOT) -> Deps:
    """The live client, guard, catalogue store, embedding model and Jamendo client. Needs the night's secrets.

    store is the plain state store, not the one the night closes: the join runs after the night's budget ends.
    """
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key or os.environ.get("ZEITGEIST_LIVE_LLM") != "1":
        raise RuntimeError("no live client")
    from google import genai

    from scripts.build_music_catalogue import COLLECTION, MODEL, FirestoreStore, ModelFilesError, fastembed_function
    from src.zeitgeist.spend_guard import get_spend_guard

    try:
        embed, revision = fastembed_function()
    except ModelFilesError as error:
        raise choice.Stop(error.reason) from None
    return Deps(raw_client=genai.Client(api_key=key), base_guard=get_spend_guard(credential_keys={"gemini": key}),
                catalogue_store=FirestoreStore(store, COLLECTION), embed=embed, model=MODEL, revision=revision,
                jamendo=jamendo_api.client_from_environment(), join=join_for(store, root))


# The title list is rebuilt after the night when its header is older than this many days; the build has its own limit.
REBUILD_AFTER_DAYS = 7
REBUILD_SECONDS = 2400.0
NO_REBUILD = ("error", "timeout", "wrong_store", "source_withdrawn")


def rebuild_catalogue(store: Any, today: date) -> str:
    from scripts.build_music_catalogue import rebuild_if_old

    return rebuild_if_old(store, today, after_days=REBUILD_AFTER_DAYS)


def refresh_catalogue(store: Any, line: str, today: date, seconds: float) -> Optional[str]:
    """After the night's result is stored: rebuild an old title list, with its own time limit.

    Returns one word, or None when nothing was asked. It never raises and never changes the night's line or exit code;
    a build that fails or hangs leaves the old list in force.
    """
    if line.split()[0].split("=")[1] in NO_REBUILD:
        return None
    box: Dict[str, str] = {}
    try:
        finished = run_with_budget(lambda: box.update(word=rebuild_catalogue(store, today)), seconds, name="catalogue")
    except Exception:
        return "failed"
    word = box.get("word", "failed") if finished else "timeout"
    return None if word == "fresh" else word


def main(argv: Optional[List[str]] = None) -> int:
    if os.environ.get(SWITCH) != "1":
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default=None)
    try:
        with redirect_stderr(StringIO()):
            args = parser.parse_args(argv)
    except SystemExit:
        print(LINE % ("error", 0, "0.00000", 0))
        return 0
    day = args.date or datetime.now(NEW_YORK).date().isoformat()
    out = sys.stdout
    shared = None
    try:
        from src.state_store import FirestoreStateStore, get_state_store

        store = get_state_store(repo_root=ROOT)
        if not isinstance(store, FirestoreStateStore):
            # Only the shared store keeps the month's holds across runners.
            print(LINE % ("wrong_store", 0, "0.00000", 0), file=out)
            return 0
        line = run_night(day, store, lambda: real_deps(store))
        shared = store
    except BaseException:
        line = LINE % ("error", 0, "0.00000", 0)
    print(line, file=out)
    if shared is not None:
        word = refresh_catalogue(shared, line, datetime.now(NEW_YORK).date(), REBUILD_SECONDS)
        if word:
            print(f"catalogue={word}", file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
