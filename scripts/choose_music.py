#!/usr/bin/env python3
"""The night's music choice, run after the edition is public. It exits 0 in every case and prints one line.

Off unless ZEITGEIST_SOUNDTRACK is 1. It reads the edition's posts from the private evidence archive, makes three
model calls through the spend guard and its own limits (src/sound/limits.py), checks the chosen track on Jamendo,
and only for a piece writes data/soundtrack.json and data/soundtrack_recording.json and pushes them. Last, after the night's
reason is stored and only while ZEITGEIST_LISTEN_PAGE is 1, it asks the listening page's join for the night's page files and
pushes those in a push of their own. It never changes a file or a state of
the edition; its only writes are its own run record, the note about its page, the public files and its own pushes.

The private record soundtrack:<date> is saved as "started" before any call and holds every hold before its call. After the
night's reason is stored, the titles it considered are kept apart from it (src/sound/candidates.py).
The public line is: soundtrack=<reason> calls=<n> held=<usd> seconds=<n>. It never holds text from a post or a reply.
"""
from __future__ import annotations

import argparse
import hashlib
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

from src.sound import candidates, catalogue, checks, choice, handover, limits, withdrawn
from src.sound import jamendo as jamendo_api
from src.zeitgeist import evidence_archive, listen_handover, run_record
from src.zeitgeist.own_group import ClosableStore, run_with_budget
from src.zeitgeist.spend_guard import guard_genai_client

SWITCH = "ZEITGEIST_SOUNDTRACK"
KIND = "soundtrack"
RECORD_LIMIT = 500
# Steps 1 to 7 together, at most; a night gets less when the job has less left for it.
TOTAL_SECONDS = 300
# One push, and after one that failed all questions to the remote together.
PUSH_SECONDS = 60
REMOTE_CHECK_SECONDS = 20
REQUEST_SECONDS = 60
PIECE_PATH = "data/soundtrack.json"
RECORDING_PATH = "data/soundtrack_recording.json"
MAX_JOINED_FILES = 3
BOT_EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
JOIN_SECONDS = 60
# Endings that ask for no page: there is no edition to show, or the piece is not public, and a page with music would run ahead
# of it. After a failed push the next start finds the night's record and asks for the page.
NO_PAGE = ("no_new_edition", "publish_failed")
LINE = "soundtrack=%s calls=%d held=%s seconds=%d"
# Reasons that leave no record when they come before the night's record is made: the night was not attempted.
LOG_ONLY = ("no_new_edition", "already_tried", "withdrawn", "source_withdrawn")
# The record a start makes to claim the replacing of a night's record; it is not a night, so no count reads it.
CLAIM_KIND = "soundtrack_retry"
# The note about the night's page: a record of its own, so that a late note never writes over another start's night.
PAGE_NOTE_KIND = "soundtrack_page"
# The time that each of the last two writes (the night's own record, the note of its page) may take; one that is slower is left behind.
WRITE_SECONDS = 10.0
# The private record that takes every Jamendo track out of use; written by the take-down tool.
JAMENDO_WITHDRAWN = "withdrawn:all-jamendo"
NEW_YORK = ZoneInfo("America/New_York")


def run_id(day: str) -> str:
    return f"{KIND}:{day}"


def page_note_id(day: str) -> str:
    return f"{PAGE_NOTE_KIND}:{day}"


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
    candidate_store: Any
    clock: Callable[[], float] = time.monotonic


class Remembering:
    """Jamendo as the check sees it, keeping each live track so the piece can be written from it, and the titles that were
    found with what the check said of their tracks."""

    def __init__(self, jamendo: Any) -> None:
        self._jamendo = jamendo
        self.live: Dict[str, Any] = {}
        self.titles: Sequence[Any] = ()
        self.judged: Dict[str, Optional[str]] = {}

    def found(self, titles: Sequence[Any]) -> Sequence[Any]:
        self.titles = titles
        return titles

    def said(self, track: Any, why: Optional[str]) -> Optional[str]:
        self.judged[str(track["id"])] = why
        return why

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
        self.deps: Any = None
        self.seen: Optional[Remembering] = None

    def start(self, fields: Any) -> bool:
        """Make the record with a create-only write; False when one is already there. Raises if it was not kept."""
        self.record.update(fields)
        made = run_record.create_run_record(self.store, run_id(self.day), self.record)
        if made is None:
            raise OSError("record not stored")
        self.created = made
        return made

    def replace(self, fields: Any) -> None:
        """Save over the record that this start has claimed the replacing of, never deleting it first: a delete that is sent again
        after a late answer would take the record of another start that has paid since. Raises if it was not kept."""
        self.record.update(fields)
        if not run_record.write_run_record(self.store, run_id(self.day), self.record):
            raise OSError("record not stored")
        self.created = True

    def save(self, fields: Any) -> None:
        self.record.update(fields)
        if not run_record.write_run_record(self.store, run_id(self.day), self.record):
            raise OSError("record not stored")


@dataclass
class Decision:
    reason: str
    edition: Optional[Edition] = None
    live: Any = None


def _claim_id(day: str, earlier: Dict[str, Any]) -> str:
    """The id of the one claim that a start makes before it replaces the record it has read."""
    seen = hashlib.sha256(json.dumps(earlier, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return f"{run_id(day)}:retry:{seen}"


def _retryable(record: Dict[str, Any]) -> bool:
    """A night that ended on the model files before any call: no hold, no money spent."""
    return record.get("reason") == "model_files" and not record.get("held_usd")


def _night_taken_down(store: Any, day: str) -> Optional[str]:
    """The reason when a take-down stops any piece for this night, else None."""
    if store.load_run_record(f"withdrawn:{day}") is not None:
        return "withdrawn"
    return "source_withdrawn" if store.load_run_record(JAMENDO_WITHDRAWN) is not None else None


def _last_word(store: Any, day: str, decision: Decision) -> str:
    """Asked last before publishing, because the calls take minutes: "chosen", or the reason why the piece may not go out after
    all. Raises when the take-downs cannot be read."""
    if not _unchanged(store, day, decision.edition):
        return "stale_edition"
    named = withdrawn.names(withdrawn.load_marks(store), decision.live["url"], decision.live["maker"])
    return _night_taken_down(store, day) or ("none_passed_checks" if named else "chosen")


def decide(run: Run, make_deps: Callable[[], Deps]) -> Decision:
    """Steps 1 to 7. Raises choice.Stop for a night that ends before the three calls."""
    day = run.day
    earlier = run.store.load_run_record(run_id(day))
    if earlier is not None and not _retryable(earlier):
        raise choice.Stop("already_tried")
    if taken_down := _night_taken_down(run.store, day):
        raise choice.Stop(taken_down)
    edition = read_edition(run.store, day)
    if not checks.word_fits(edition.word):
        # The public files would refuse it after three paid calls: refuse it now.
        raise choice.Stop("not_public")
    history = run.store.load_run_records(kind=KIND, limit=RECORD_LIMIT)
    try:
        room = limits.month_room(history, day)
    except limits.LimitRefused as error:
        raise choice.Stop(error.reason) from None
    if room < sum(limits.CALL_USD, Decimal("0")):
        # Start no night that cannot finish: a call sent and then refused is money spent for nothing.
        raise choice.Stop("month_limit")
    if earlier is not None:
        # The record only says the model files were wrong: nothing was paid, so the night may start again. Of two starts
        # that read the same record, only the one that makes the claim for it may replace it; the claim names the record
        # that was read, so a record that is new has its own.
        if not run_record.create_run_record(run.store, _claim_id(day, earlier), {"kind": CLAIM_KIND, "date": day}):
            raise choice.Stop("already_tried")
    fields = {"record_schema": 1, "kind": KIND, "date": day, "reason": "started", "held_usd": [],
              "written_at": datetime.now(timezone.utc).isoformat()}
    if earlier is not None:
        run.replace(fields)
    elif not run.start(fields):
        raise choice.Stop("already_tried")
    deps = run.deps = make_deps()
    try:
        made = catalogue.load(deps.catalogue_store, today=date.fromisoformat(day), model=deps.model,
                              revision=deps.revision)
    except catalogue.CatalogueError as error:
        raise choice.Stop(error.reason) from None
    run.save({"catalogue": f"{made.model} {made.revision}"})
    night = run.night = limits.NightGuard(deps.base_guard, lambda holds: run.save({"held_usd": holds}), room)
    client = guard_genai_client(deps.raw_client, night, request_timeout_seconds=REQUEST_SECONDS)
    used_tracks, used_makers = checks.recently_used(history, date.fromisoformat(day))
    taken_down = withdrawn.load_marks(run.store)
    seen = run.seen = Remembering(deps.jamendo)
    outcome = choice.choose(
        edition.posts, edition.word, edition.phrase, client=client,
        nearest=lambda unsaid, phrase: seen.found(catalogue.nearest_titles(made, deps.embed, unsaid, phrase)),
        check_track=lambda track: seen.said(track, checks.judge_track(track, seen, used_tracks, used_makers, taken_down)),
        clock=deps.clock, write_record=run.save, describe=seen.facts)
    if outcome.detail:
        run.save({"error_class": outcome.detail})
    reason = outcome.reason
    if not night.clean():
        run.save({"tell_owner": True})
        reason = "ledger_not_clean"
    live = seen.live.get(str(outcome.track["id"])) if reason == "chosen" else None
    return Decision(reason, edition, live)


def keep_candidates(store: Any, deps: Any, record_id: str, record: Dict[str, Any], seen: Optional[Remembering]) -> None:
    """Store the titles that were found, beside the night's own record; nothing while all of the source is taken down.

    It may raise or hang: a caller runs it after that record is stored, in run_with_budget, where a fault costs the part only.
    """
    if seen is None or not seen.titles or store.load_run_record(JAMENDO_WITHDRAWN) is not None:
        return
    candidates.save(deps.candidate_store, record_id, record, candidates.rows(seen.titles, seen.judged, record))


# the public files


def build_files(day: str, edition: Edition, live: Dict[str, Any]) -> Tuple[dict, dict]:
    """The piece and the recording facts, by the check that the track passed before it was a candidate."""
    if live["loudness"] is None:
        raise ValueError("no loudness")
    return checks.public_files(day, edition.word, live)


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
               clock: Callable[[], float] = time.monotonic, seconds: float = PUSH_SECONDS, attempts: int = 3,
               drop_own_music: bool = False) -> bool:
    """Commit exactly these files and push, rebasing once more on a rejection. Not the edition's own push.

    That one marks the edition's state for repair when it fails, which a music push must never do.

    drop_own_music is for the sweep that takes a taken-down piece out of a page: when the only commit waiting to be pushed is
    this job's own commit of the night's two music files (a push of them that failed), that commit is taken back, its files
    stay in the working tree and are not committed, and the push goes on. Any other waiting commit still stops the push.
    """
    def ran(until: float, *args: str) -> Any:
        left = until - clock()
        if left <= 0:
            raise subprocess.TimeoutExpired("git", seconds)
        return run(["git", *args], cwd=str(root), capture_output=True, timeout=left)

    deadline = clock() + seconds

    def git(*args: str) -> bool:
        return ran(deadline, *args).returncode == 0

    def on_remote() -> bool:
        """Whether our commit is in the remote branch: a push can be taken and its answer still come late.

        The branch is fetched first, and it may have moved on since, so the test is "is an ancestor", not "is equal".
        """
        until = clock() + REMOTE_CHECK_SECONDS
        try:
            out = ran(until, "rev-parse", "--abbrev-ref", "HEAD").stdout
            branch = (out.decode() if isinstance(out, bytes) else str(out or "")).strip()
            return (bool(branch) and ran(until, "fetch", "origin", branch).returncode == 0
                    and ran(until, "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD").returncode == 0)
        except (subprocess.TimeoutExpired, OSError):
            return False

    def only_own_music_waits() -> bool:
        """Whether every commit that is not on the upstream branch is this job's and changes only the two music files."""
        waiting = ran(deadline, "log", "--format=%ae", "@{u}..HEAD")
        changed = ran(deadline, "diff", "--name-only", "@{u}", "HEAD")
        if waiting.returncode != 0 or changed.returncode != 0:
            return False
        text = lambda out: (out.decode() if isinstance(out, bytes) else str(out or "")).split()
        return (bool(text(waiting.stdout)) and set(text(waiting.stdout)) == {BOT_EMAIL}
                and bool(text(changed.stdout)) and set(text(changed.stdout)) <= {PIECE_PATH, RECORDING_PATH})

    try:
        git("config", "user.name", "github-actions[bot]")
        git("config", "user.email", BOT_EMAIL)
        # A plain push also sends any commit made before ours, so none may wait to be pushed.
        if not git("merge-base", "--is-ancestor", "HEAD", "@{u}"):
            if not (drop_own_music and only_own_music_waits() and git("reset", "--mixed", "@{u}")):
                return False
        if drop_own_music:
            # The sweep also takes files away: a path that is gone from the checkout is part of the commit when the repository
            # has it, and is left out when it never did.
            paths = [path for path in paths if (root / path).exists() or git("ls-files", "--error-unmatch", "--", path)]
            if not paths:
                return True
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


def publish(root: Path, day: str, decision: Decision, push: Callable[..., bool]) -> str:
    """Write the two files for a piece and push them; the reason the night ends with."""
    piece, recording = build_files(day, decision.edition, decision.live)
    _write(root, PIECE_PATH, piece)
    _write(root, RECORDING_PATH, recording)
    return "chosen" if push(root, [PIECE_PATH, RECORDING_PATH], f"Add the music for {day}") else "publish_failed"


def hand_over(root: Path, day: str, store: Any, join: Callable[[str], Any], push: Callable[..., bool], *,
              keep_current: bool = False) -> Optional[str]:
    """Ask the listening page's join for its files and push them, in a push of their own. Returns a short note, never raises.

    With keep_current a page that is current is left alone, and the answer is None. The join and the push each have their
    own time limit. What goes wrong here costs the page and nothing else.
    """
    box: Dict[str, Any] = {}

    def ask() -> None:
        if keep_current and handover.has_current_page(day, store, root):
            box["note"] = None
            return
        answer = join(day)
        if isinstance(answer, (list, tuple)):
            box["files"] = [p for p in (_public_path(root, item) for item in answer[:MAX_JOINED_FILES]) if p]
            box["note"] = f"{len(box['files'])} files"
        else:
            box["note"] = str(answer)[:40] if isinstance(answer, str) else "no_files"

    try:
        finished = run_with_budget(ask, JOIN_SECONDS, name="join")
    except Exception as error:
        return f"join_failed {type(error).__name__}"
    if not finished:
        return "join_timeout"
    if "note" not in box:
        return "join_failed"
    if box.get("files"):
        try:
            pushed = push(root, box["files"], f"Add the listening page for {day}")
        except Exception:
            pushed = False
        if not pushed:
            return box["note"] + " push_failed"
    return box["note"]


def sweep_files(root: Path, paths: Sequence[str], message: str, **limits_: Any) -> bool:
    """The push of the sweep: as push_files, and not stopped by this job's own music commit that was never pushed."""
    return push_files(root, paths, message, drop_own_music=True, **limits_)


def silence_pages(root: Path, store: Any, push: Callable[..., bool], seconds_left: Optional[Callable[[], float]] = None) -> None:
    """The last step of a start: every night's page that holds a piece which a take-down names is written again without it, one
    push for each night, and a push that fails is tried once more. Never raises.

    The take-downs are read from the store here, all of them, so one whose own run never changed a file or never pushed is
    answered by the next start of any night. Where they cannot be read every page stays as it is. A night whose push fails is
    reported in its page note (the owner is told) and the next start tries again.
    """
    try:
        taken = handover.TakeDowns(store)
        days = handover.pages_with_a_piece(root)
        piece_day = handover.taken_down_piece_day(root, taken)
    except Exception:
        return

    def send(files: List[str], day: str, message: str) -> bool:
        """One push for a night, tried once more; a failure is noted for the owner."""
        pushed, why = False, "silence_push_failed"
        for _ in range(2):
            if seconds_left is not None and seconds_left() < PUSH_SECONDS + REMOTE_CHECK_SECONDS:
                why = "silence_no_time"
                break
            try:
                pushed = bool(push(root, files, message))
            except Exception:
                pushed = False
            if pushed:
                break
        if not pushed:
            try:
                run_record.write_run_record(store, page_note_id(day), {
                    "record_schema": 1, "kind": PAGE_NOTE_KIND, "date": day, "join": why, "tell_owner": True,
                    "written_at": datetime.now(timezone.utc).isoformat()})
            except Exception:
                pass
        return pushed

    def piece_files() -> List[str]:
        """The two record files of a piece that a take-down names, taken away from the checkout; the push removes them."""
        for path in (PIECE_PATH, RECORDING_PATH):
            try:
                (root / path).unlink(missing_ok=True)
            except OSError:
                pass
        return [PIECE_PATH, RECORDING_PATH]

    removed = False
    for day in days:
        try:
            written = handover.silence(day, taken, root)
        except Exception:
            continue
        files = [path for path in (_public_path(root, item) for item in (written or [])[:MAX_JOINED_FILES]) if path]
        if day == piece_day and not removed:
            files, removed = files + piece_files(), True
        if files and not send(files, day, f"Take the music out of the listening page for {day}"):
            return
    if piece_day and not removed:
        send(piece_files(), piece_day, f"Take the music of {piece_day} out of the record files")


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
              total_seconds: float = TOTAL_SECONDS, join: Optional[Callable[[str], Any]] = None,
              seconds_left: Optional[Callable[[], float]] = None,
              sweep_push: Optional[Callable[..., bool]] = None) -> str:
    """Run the night and return its public line. Never raises.

    After the night's reason is stored, join (the listening page's join, for this night's date) is asked for the page's
    files, which are pushed on their own; only while the listening switch is on. Nothing that goes wrong there changes the line or the stored reason.
    Last, with the same switch, the page of every night that a take-down names is silenced (silence_pages), after any ending.
    """
    started = clock()
    closable = ClosableStore(store)
    run = Run(day, closable)
    box: Dict[str, Any] = {}

    def work() -> None:
        try:
            decision = decide(run, make_deps)
            box["reason"] = _last_word(closable, day, decision) if decision.reason == "chosen" else decision.reason
            box["decision"] = decision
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
        reason = box["reason"] if finished else "timeout"
        if reason == "chosen":
            try:
                reason = publish(root, day, box["decision"], push)
            except Exception as error:
                reason, box["error_class"] = "error", type(error).__name__
        held = sum(run.night.held, Decimal("0")) if run.night else Decimal("0")
        calls = len(run.night.held) if run.night else 0
        seconds = int(clock() - started)
        if run.created or reason not in LOG_ONLY:
            extra = {"error_class": box["error_class"]} if "error_class" in box else {}
            final = {"held_usd": [], **run.record, "record_schema": 1, "kind": KIND, "date": day, "reason": reason,
                     "calls": calls, "seconds_total": seconds, "written_at": datetime.now(timezone.utc).isoformat(), **extra}
            # Only the start that made the record may replace it; any other leaves a record that is there alone.
            def save_final() -> None:
                if run.created:
                    run_record.write_run_record(store, run_id(day), final)
                else:
                    run.created = run_record.create_run_record(store, run_id(day), final) is True
                # In the same time limit, so that the part takes none from the night or from what follows.
                keep_candidates(store, run.deps, run_id(day), final, run.seen)

            run_with_budget(save_final, WRITE_SECONDS, name="record")
        line = LINE % (reason, calls, f"{held:.5f}", seconds)
        # The reason is stored: the page comes last, and what goes wrong with it costs the page only.
        if join is not None and reason not in NO_PAGE and listen_handover.enabled():
            # The join may take the music out of a page after a night without music, so a page that is current is not asked for.
            note = hand_over(root, day, store, join, push, keep_current=reason != "chosen")
            if note is not None:
                run_with_budget(lambda: run_record.write_run_record(store, page_note_id(day), {
                    "record_schema": 1, "kind": PAGE_NOTE_KIND, "date": day, "join": note,
                    "written_at": datetime.now(timezone.utc).isoformat()}), WRITE_SECONDS, name="note")
        if join is not None and listen_handover.enabled():
            silence_pages(root, store, sweep_push or push, seconds_left)
    finally:
        # After a timeout the worker is still running and may print or log: the output stays off until the program
        # ends, and main prints the line to the stream it saved.
        if finished:
            sys.stdout, sys.stderr = shown
            logging.disable(logging.NOTSET)
    return line


def join_for(store: Any, root: Path) -> Callable[[str], Any]:
    """The listening page's join, for this store and checkout: the night's date in, the files written (or a reason) out."""
    return lambda day: handover.join(day, store, root)


def candidate_store(store: Any) -> Any:
    """Where the candidates of the nights are kept: a collection of their own in the edition's private Firestore store."""
    from scripts.build_music_catalogue import FirestoreStore

    return FirestoreStore(store, candidates.COLLECTION)


def real_deps(store: Any) -> Deps:
    """The live client, guard, catalogue store, embedding model and Jamendo client. Needs the night's secrets."""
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
                jamendo=jamendo_api.client_from_environment(), candidate_store=candidate_store(store))


# The title list is rebuilt after the night when its header is older than this many days; the build has its own limit.
REBUILD_AFTER_DAYS = 7
# The night's job has 10 minutes and holds the shared queue while it runs, so the rebuild gets what is left of them (less
# a margin), up to this cap. It is time for the listing of about 170 requests, one a second, and for the embedding; a build
# that needs more waits for a job of its own, which stores the list through build_music_catalogue.py.
REBUILD_SECONDS = 540.0
JOB_SECONDS = 600.0
JOB_MARGIN_SECONDS = 60.0
# The job's own start in epoch seconds, set by its first step: the checkout and the installation use the job's time too.
JOB_STARTED = "SOUNDTRACK_JOB_STARTED"
# What the checkout and the installation are taken to have used when the start is not told: the slowest setup that was seen.
SETUP_SECONDS = 180.0
# A night with less than this is not started: it could pay for a call and then be cut.
MIN_NIGHT_SECONDS = 120.0
MIN_REBUILD_SECONDS = 60.0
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


def _job_age() -> float:
    """The seconds since the job started; SETUP_SECONDS when the start is not told or cannot be true.

    A job told to be as old as its limit or older is returned as it is: no time is left for any night."""
    try:
        age = time.time() - float(os.environ[JOB_STARTED])
    except (KeyError, ValueError):
        return SETUP_SECONDS
    return age if age >= 0 else SETUP_SECONDS


def _seconds_after_the_choice() -> float:
    """The limits of what follows the choice: the piece's push, and with the listening switch on the join and the page's push."""
    one_push = PUSH_SECONDS + REMOTE_CHECK_SECONDS
    if not listen_handover.enabled():
        return one_push + WRITE_SECONDS
    # the piece's push, the join, the page's push, the sweep's push, and the last two writes
    return one_push + JOIN_SECONDS + 2 * one_push + 2 * WRITE_SECONDS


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
    began = time.monotonic() - _job_age()

    def left() -> float:
        return JOB_SECONDS - JOB_MARGIN_SECONDS - (time.monotonic() - began)

    shared = None
    try:
        from src.state_store import FirestoreStateStore, get_state_store

        store = get_state_store(repo_root=ROOT)
        if not isinstance(store, FirestoreStateStore):
            # Only the shared store keeps the month's holds across runners.
            print(LINE % ("wrong_store", 0, "0.00000", 0), file=out)
            return 0
        seconds = min(TOTAL_SECONDS, left() - _seconds_after_the_choice())
        if seconds < MIN_NIGHT_SECONDS:
            # Too little time for the choice: the sweep goes first, and no night is started.
            if listen_handover.enabled():
                silence_pages(ROOT, store, sweep_files, left)
            print(LINE % ("no_time", 0, "0.00000", 0), file=out)
            return 0
        # The join gets the plain store, not the one the night closes: it runs after the night's budget ends.
        line = run_night(day, store, lambda: real_deps(store), total_seconds=seconds, join=join_for(store, ROOT),
                         seconds_left=left, sweep_push=sweep_files)
        shared = store
    except BaseException:
        line = LINE % ("error", 0, "0.00000", 0)
    # The line is out before the rebuild starts: a stop during the rebuild must not take it along.
    print(line, file=out, flush=True)
    if shared is not None:
        seconds = min(REBUILD_SECONDS, left())
        if seconds < MIN_REBUILD_SECONDS:
            word = "no_time" if line.split()[0].split("=")[1] not in NO_REBUILD else None
        else:
            word = refresh_catalogue(shared, line, datetime.now(NEW_YORK).date(), seconds)
        if word:
            print(f"catalogue={word}", file=out, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
