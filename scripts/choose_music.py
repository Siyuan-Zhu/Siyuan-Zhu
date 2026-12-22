#!/usr/bin/env python3
"""The night's music choice, run after the edition is public. It exits 0 in every case and prints one line.

Off unless ZEITGEIST_SOUNDTRACK is 1. It reads the edition's posts from the private evidence archive, makes three
model calls through the spend guard and its own limits (src/sound/limits.py), and checks the chosen track on Jamendo. It
writes nothing public itself: the night's result, with the piece, is stored in its private record, and then one step
(src/sound/public_state.py) makes the public branch say what the stored results and the take-downs say. So a piece whose push
was lost goes out with the next start, and is not paid for again. It never changes a file or a state of the edition; its only
writes are its own run record, the note about that step, and what that step pushes.

The private record soundtrack:<date> is saved as "started" before any call and holds every hold before its call. After the
night's reason is stored, the titles it considered are kept apart from it (src/sound/candidates.py).
The public line is: soundtrack=<reason> calls=<n> held=<usd> seconds=<n>. It never holds text from a post or a reply.
The line of the step follows it: music_public=<main_clean, or the trouble> and its counts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
from contextlib import redirect_stderr
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.sound import candidates, catalogue, checks, choice, limits, measured_night, parts, roles, withdrawn
from src.sound import jamendo as jamendo_api
from src.sound.measured import Night, Reader
from src.sound.public_state import Report, make_right
from src.zeitgeist import evidence_archive, listen_handover, run_record
from src.zeitgeist.own_group import ClosableStore, run_with_budget
from src.zeitgeist.spend_guard import guard_genai_client

SWITCH = "ZEITGEIST_SOUNDTRACK"
KIND = "soundtrack"
RECORD_LIMIT = 500
# Steps 1 to 7 together, at most; a night gets less when the job has less left for it.
TOTAL_SECONDS = 300
# The step that makes the public state right: with the listening pages, and without them.
PUBLIC_SECONDS = 290
PUBLIC_SECONDS_WITHOUT_PAGES = 120
REQUEST_SECONDS = 60
LINE = "soundtrack=%s calls=%d held=%s seconds=%d"
# Reasons that leave no record when they come before the night's record is made: the night was not attempted.
LOG_ONLY = ("no_new_edition", "already_tried", "withdrawn", "source_withdrawn", *withdrawn.UNSURE)
# The record a start makes to claim the replacing of a night's record; it is not a night, so no count reads it.
CLAIM_KIND = "soundtrack_retry"
# The note about the public step: a record of its own, so that a late note never writes over another start's night.
PAGE_NOTE_KIND = "soundtrack_page"
# The time that one of the last writes (the night's own record, tried twice, and the note) may take; one that is slower is left behind.
WRITE_SECONDS = 10.0
NEW_YORK = ZoneInfo("America/New_York")
# The published word and sentence of every edition. The other nights of a choice by measure: this many before the night. Those of
# the last days before it come with their posts too, because they may share a post with it.
FEED = ROOT / "data/pulse_feed.json"
EARLIER_NIGHTS = 30
NEAR_DAYS = 7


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
    post_ids: Tuple[str, ...] = ()
    expected: Optional[int] = None  # how many posts the group names; None when not known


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
        posts, post_ids = [], []
        for url_hash in group["item_hashes"]:
            row = rows.get(url_hash)
            if row:
                title = (row.get("title") or "").strip()
                body = (row.get("summary_clean") or row.get("summary") or "").strip()
                posts.append(title if body in ("", title) else f"{title}\n{body}")
                post_ids.append(str(url_hash))
        if not isinstance(word, str) or not word.strip() or not isinstance(phrase, str):
            raise ValueError("no word")
    except Exception:
        raise choice.Stop("archive_missing") from None
    return Edition(word, phrase, posts, str(daily[0]["run_id"]), tuple(post_ids), len(group["item_hashes"]))


class _ListedOnce:
    """The store for reading several editions: the records of the runs are listed once, not again for each edition."""

    def __init__(self, store: Any) -> None:
        self._daily = store.load_run_records(kind="daily_run", limit=RECORD_LIMIT)
        self.load_evidence_archive_doc = store.load_evidence_archive_doc

    def load_run_records(self, **_: Any) -> List[Dict[str, Any]]:
        return self._daily


def earlier_nights(store: Any, day: str) -> Tuple[List[Night], Dict[str, Any], Callable[[Night], Night]]:
    """The editions before this night, newest first; what could not be read, for the night's record; and the function that gives
    one of them with its posts, which raises when they cannot be read.

    Word and sentence come from the public feed, posts from the private archive. The nights of the last days bring their posts at
    once; one of them whose posts cannot be read is left out, because it may share a post with this night. Nothing here ends a night.
    """
    listed: List[_ListedOnce] = []

    def posts_of(night: Night) -> Night:
        if not listed:
            listed.append(_ListedOnce(store))
        edition = read_edition(listed[0], night.day)
        return Night(night.word, night.sentence, tuple(edition.posts), edition.post_ids, night.day)

    try:
        entries = [(entry["date"], entry["word"], entry["gloss"]) for entry in json.loads(FEED.read_text(encoding="utf-8"))["entries"]]
        entries = sorted((entry for entry in entries if entry[0] < day), reverse=True)[:EARLIER_NIGHTS]
        first_near = str(date.fromisoformat(day) - timedelta(days=NEAR_DAYS))
    except (OSError, ValueError, KeyError, TypeError):
        return [], {"nights_unread": 0, "feed_unread": True}, posts_of
    nights, unread = [], 0
    for when, word, sentence in entries:
        night = Night(word, sentence, day=when)
        try:
            nights.append(posts_of(night) if when >= first_near else night)
        except Exception:
            unread += 1
    return nights, {"nights_unread": unread}, posts_of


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
    # Only for a choice by measure: whether a play address answers, and how texts are read (measured.Reader).
    plays: Any = None
    reader: Any = None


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
        self.left: Callable[[], float] = lambda: float("inf")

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


def _night_taken_down(taken: withdrawn.TakeDowns, day: str) -> Optional[str]:
    """The reason when a take-down stops any piece for this night, else None."""
    if day in taken.nights | taken.pages:
        return "withdrawn"
    return "source_withdrawn" if "jamendo" in taken.sources else None


def _last_word(store: Any, day: str, decision: Decision) -> str:
    """Asked last before the result is stored, because the calls take minutes: "chosen", or the reason why the piece may not go
    out after all. Where the list of take-downs is not to be trusted now, or has an entry that nobody reads, the paid piece is kept:
    the step that makes it public reads the list itself, and puts nothing out until it can."""
    if not _unchanged(store, day, decision.edition):
        return "stale_edition"
    try:
        taken = withdrawn.checked(store)
    except withdrawn.Unsure:
        return "chosen"
    named = withdrawn.names(taken.marks, decision.live["url"], decision.live["maker"])
    return _night_taken_down(taken, day) or ("none_passed_checks" if named else "chosen")


def by_measure(store: Any, deps: Any, made: Any, day: str, edition: Edition, *, history: Any, marks: Any, save: Callable[[Any], None],
               seen: Remembering, client: Any = None, left: Callable[[], float] = lambda: float("inf"),
               money: Callable[[], Decimal] = lambda: Decimal("Infinity")) -> choice.Outcome:
    """The night's piece by measure (src/sound/measured_night.py), with the earlier nights read for it."""
    others, note, posts_of = earlier_nights(store, day)
    save({"chooser": measured_night.MEASURED, **note})
    return measured_night.choose(
        Night(edition.word, edition.phrase, tuple(edition.posts), edition.post_ids, day), others, made, reader=deps.reader,
        plays=deps.plays, used=measured_night.used_lately(history, day), marks=marks, day=day, write_record=save, client=client,
        posts_of=posts_of, left=left, money=money, seen=seen)


def decide(run: Run, make_deps: Callable[[], Deps]) -> Decision:
    """Steps 1 to 7. Raises choice.Stop for a night that ends before the three calls.

    A night by measure needs no call: money, the client and the ledger can take the model away from it, never the night."""
    day = run.day
    asks = measured_night.way() == measured_night.QUESTIONS
    earlier = run.store.load_run_record(run_id(day))
    if earlier is not None and not _retryable(earlier):
        raise choice.Stop("already_tried")
    try:
        taken = withdrawn.checked(run.store)
    except withdrawn.Unsure as error:
        # A list that may be short must not let a piece be paid for that a take-down names.
        raise choice.Stop(error.reason) from None
    if taken_down := _night_taken_down(taken, day):
        raise choice.Stop(taken_down)
    if taken.unread or taken.nameless:  # it may mean this night, or the very piece
        raise choice.Stop("take_down_without_a_name")
    edition = read_edition(run.store, day)
    if not checks.word_fits(edition.word):
        # The public files would refuse it after three paid calls: refuse it now.
        raise choice.Stop("not_public")
    history = run.store.load_run_records(kind=KIND, limit=RECORD_LIMIT)
    try:
        room = limits.month_room(history, day)
    except limits.LimitRefused as error:
        if asks:
            raise choice.Stop(error.reason) from None
        room = Decimal("0")
    if asks and room < sum(limits.CALL_USD, Decimal("0")):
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
        made = made if asks else measured_night.whole(made)
    except catalogue.CatalogueError as error:
        raise choice.Stop(error.reason) from None
    run.save({"catalogue": f"{made.model} {made.revision}"})
    money = {} if asks else {"call_usd": roles.CALL_USD, "night_usd": roles.NIGHT_USD, "settles": True}
    night = run.night = limits.NightGuard(deps.base_guard, lambda holds: run.save({"held_usd": holds}), room, **money)
    client = None if deps.raw_client is None else guard_genai_client(deps.raw_client, night, request_timeout_seconds=REQUEST_SECONDS)
    seen = run.seen = Remembering(deps.jamendo)
    if asks:
        used_tracks, used_makers = checks.recently_used(history, date.fromisoformat(day))
        outcome = choice.choose(
            edition.posts, edition.word, edition.phrase, client=client,
            nearest=lambda unsaid, phrase: seen.found(catalogue.nearest_titles(made, deps.embed, unsaid, phrase)),
            check_track=lambda track: seen.said(track, checks.judge_track(track, seen, used_tracks, used_makers, taken.marks)),
            clock=deps.clock, write_record=run.save, describe=seen.facts)
    else:
        outcome = by_measure(run.store, deps, made, day, edition, history=history, marks=taken.marks, save=run.save, seen=seen,
                             client=client, left=run.left, money=night.left)
        # Goes out with the next save. A start that dies before it leaves the holds, which then count in full.
        run.record["cost_usd"] = [str(cost) for cost in night.costs()]
    if outcome.detail:
        run.save({"error_class": outcome.detail})
    reason = outcome.reason
    if not night.clean():
        run.save({"tell_owner": True})
        reason = "ledger_not_clean" if asks else reason
    live = seen.live.get(str(outcome.track["id"])) if reason == "chosen" else None
    return Decision(reason, edition, live)


def keep_candidates(store: Any, deps: Any, record_id: str, record: Dict[str, Any], seen: Optional[Remembering]) -> None:
    """Store the titles that were found, beside the night's own record, without those that a take-down names; nothing while all
    of the source is taken down.

    It may raise or hang: a caller runs it after that record is stored, in run_with_budget, where a fault costs the part only.
    """
    if seen is None or not seen.titles:
        return
    taken = withdrawn.checked(store, count_needed=False)
    if "jamendo" in taken.sources:
        return
    marks = taken.marks
    makers = {track: live.get("maker") for track, live in seen.live.items() if live}
    rows = candidates.rows(seen.titles, seen.judged, record, makers)
    gone = {row["maker"] for row in rows if withdrawn.names(marks, None, row["name"])}
    tracks = {row["track"] for row in rows if row["maker"] in gone or row["track"] in marks[0]}
    told, rows = parts.without(record, rows, tracks.__contains__)
    if told != record:
        run_record.write_run_record(store, record_id, told)
    candidates.save(deps.candidate_store, record_id, record, rows)


# the public files


def build_files(day: str, edition: Edition, live: Dict[str, Any]) -> Tuple[dict, dict]:
    """The piece and the recording facts, by the check that the track passed before it was a candidate."""
    if live["loudness"] is None:
        raise ValueError("no loudness")
    return checks.public_files(day, edition.word, live)


# the whole night


def _unchanged(store: Any, day: str, edition: Edition) -> bool:
    """Whether the day's published word and run are still what the choice started from."""
    try:
        now = read_edition(store, day)
    except Exception:
        return False
    return (now.word, now.run_id) == (edition.word, edition.run_id)


def run_night(day: str, store: Any, make_deps: Callable[[], Deps], *, public: Optional[Callable[[], Report]] = None,
              clock: Callable[[], float] = time.monotonic, total_seconds: float = TOTAL_SECONDS,
              public_seconds: float = PUBLIC_SECONDS) -> str:
    """Run the night and return its public line. Never raises.

    After the night's result is stored, public (the step that makes the public state right) is called once, after any ending.
    Nothing that goes wrong there changes the stored result; the line says publish_failed when tonight's piece is not out yet.
    """
    started = clock()
    closable = ClosableStore(store)
    run = Run(day, closable)
    run.left = lambda: total_seconds - (clock() - started)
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
                piece, recording = build_files(day, box["decision"].edition, box["decision"].live)
                run.record.update(piece=piece, recording=recording)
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
                    box["stored"] = run_record.write_run_record(store, run_id(day), final)
                else:
                    made = run_record.create_run_record(store, run_id(day), final)
                    box["stored"], run.created = made is not None, made is True
                # In the same time limit, so that the part takes none from the night or from what follows.
                if box["stored"]:
                    keep_candidates(store, run.deps, run_id(day), final, run.seen)

            # Tried twice: a piece that is not in the store never goes out, and it was paid for.
            run_with_budget(save_final, WRITE_SECONDS, name="record")
            if not box.get("stored"):
                run_with_budget(save_final, WRITE_SECONDS, name="record")
        if public is not None:
            report = Report(trouble={"timeout"})

            def make_public() -> None:
                nonlocal report
                report = public()

            run_with_budget(make_public, public_seconds, name="public")
            if reason == "chosen" and not (box.get("stored") and report.current):
                reason = "publish_failed"
            if report.trouble or report.silenced or report.added or report.page:
                run_with_budget(lambda: run_record.write_run_record(store, page_note_id(day), {
                    "record_schema": 1, "kind": PAGE_NOTE_KIND, "date": day, "public": report.line(), "tell_owner": bool(report.trouble),
                    "written_at": datetime.now(timezone.utc).isoformat()}), WRITE_SECONDS, name="note")
        line = LINE % (reason, calls, f"{held:.5f}", seconds)
    finally:
        # After a timeout the worker is still running and may print or log: the output stays off until the program
        # ends, and main prints the line to the stream it saved.
        if finished:
            sys.stdout, sys.stderr = shown
            logging.disable(logging.NOTSET)
    return line


def candidate_store(store: Any) -> Any:
    """Where the candidates of the nights are kept: a collection of their own in the edition's private Firestore store."""
    return parts.FirestoreStore(store, parts.COLLECTION)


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


# The seconds that one play address may take to answer.


def title_reader(embed: Any, folder: Path) -> Reader:
    """How a night by measure reads texts: the embedding model, the words as that model's own tokenizer cuts them, and stems."""
    from py_rust_stemmers import SnowballStemmer
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()

    def words(text: str) -> List[Tuple[str, int, bool]]:
        read, found = tokenizer.encode(text, add_special_tokens=False), []
        for number, piece in zip(read.ids, read.tokens):
            if piece.startswith("##") and found:  # the rest of a word that the model does not know whole
                found[-1] = (found[-1][0] + piece[2:], found[-1][1], False)
            else:
                found.append((piece, number, True))
        return found

    return Reader(embed, words, SnowballStemmer("english").stem_word)


def measured_deps(store: Any) -> Deps:
    """What a night by measure needs: the stored list and the embedding model. It asks Jamendo nothing and needs no id for it.

    A client of the model is there only when the night has its keys; a night without one goes on by arithmetic."""
    from scripts.build_music_catalogue import COLLECTION, MODEL, FirestoreStore, ModelFilesError, fastembed_function, model_folder

    try:
        embed, revision = fastembed_function()
        reader = title_reader(embed, model_folder())
    except ModelFilesError as error:
        raise choice.Stop(error.reason) from None
    raw = guard = None
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key and os.environ.get("ZEITGEIST_LIVE_LLM") == "1":
        try:
            from google import genai

            from src.zeitgeist.spend_guard import get_spend_guard

            guard = get_spend_guard(credential_keys={"gemini": key})
            raw = genai.Client(api_key=key)
        except Exception:
            raw = guard = None
    return Deps(raw_client=raw, base_guard=guard, catalogue_store=FirestoreStore(store, COLLECTION), embed=embed, model=MODEL,
                revision=revision, jamendo=None, candidate_store=candidate_store(store), plays=jamendo_api.stream_answers,
                reader=reader)


def deps_of_the_way(store: Any) -> Deps:
    return real_deps(store) if measured_night.way() == measured_night.QUESTIONS else measured_deps(store)


# The title list is rebuilt after the night when its header is older than this many days; the build has its own limit.
REBUILD_AFTER_DAYS = 7
# The night's job has 15 minutes (its timeout-minutes; test_sound_switches_off.py compares the two) and holds the shared queue
# while it runs, so the rebuild gets what is left of them (less a margin), up to this cap. It is time for the listing of about 170
# requests, one a second, and for the embedding; a build that needs more waits for a job of its own, which stores the list through
# build_music_catalogue.py.
REBUILD_SECONDS = 540.0
JOB_SECONDS = 900.0
JOB_MARGIN_SECONDS = 60.0
# The job's own start in epoch seconds, set by its first step: the checkout and the installation use the job's time too.
JOB_STARTED = "SOUNDTRACK_JOB_STARTED"
# What the checkout and the installation are taken to have used when the start is not told: the slowest setup that was seen.
SETUP_SECONDS = 180.0
# A night with less than this is not started: it could pay for a call and then be cut.
MIN_NIGHT_SECONDS = 120.0
MIN_REBUILD_SECONDS = 60.0
NOTICE_SECONDS = 30.0
NO_REBUILD = ("error", "timeout", "wrong_store", "source_withdrawn")


def rebuild_catalogue(store: Any, today: date) -> str:
    from scripts.build_music_catalogue import rebuild_if_old

    return rebuild_if_old(store, today, after_days=REBUILD_AFTER_DAYS)


def tell_owner(store: Any, today: date, seconds: float) -> None:
    """Think of the owner's notice within these seconds; with none left, the next night does. The job must not be cut for it."""
    def tell() -> None:
        from scripts import build_music_catalogue

        build_music_catalogue.tell_owner(store, today)

    if seconds > 0:
        run_with_budget(tell, seconds, name="notice")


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


def _public_seconds() -> float:
    return PUBLIC_SECONDS if listen_handover.enabled() else PUBLIC_SECONDS_WITHOUT_PAGES


def _seconds_after_the_choice() -> float:
    """The limits of what follows the choice: the public step, and the last writes."""
    return _public_seconds() + 3 * WRITE_SECONDS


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
    reports: List[Report] = []

    def public(music: bool = True) -> Report:
        reports.append(make_right(ROOT, store, music=music, pages=music and listen_handover.enabled(),
                                  clean=lambda taken: parts.clean(candidate_store(store), store, taken, datetime.now(NEW_YORK).date()),
                                  seconds=min(_public_seconds(), left() - WRITE_SECONDS)))
        return reports[-1]

    try:
        from src.state_store import FirestoreStateStore, get_state_store

        store = get_state_store(repo_root=ROOT)
        if not isinstance(store, FirestoreStateStore):
            # Only the shared store keeps the month's holds across runners.
            print(LINE % ("wrong_store", 0, "0.00000", 0), file=out)
            return 0
        seconds = min(TOTAL_SECONDS, left() - _seconds_after_the_choice())
        if seconds < MIN_NIGHT_SECONDS:
            # Too little time for the choice: no night is started, and the take-downs are answered all the same.
            public(music=False)
            print(LINE % ("no_time", 0, "0.00000", 0), reports[-1].line(), sep="\n", file=out)
            return 0
        # The step gets the plain store, not the one the night closes: it runs after the night's budget ends.
        line = run_night(day, store, lambda: deps_of_the_way(store), total_seconds=seconds, public=public, public_seconds=_public_seconds())
        shared = store
    except BaseException:
        line = LINE % ("error", 0, "0.00000", 0)
    # The line is out before the rebuild starts: a stop during the rebuild must not take it along.
    print(line, *(report.line() for report in reports[-1:]), sep="\n", file=out, flush=True)
    if shared is not None:
        seconds = min(REBUILD_SECONDS, left())
        if seconds < MIN_REBUILD_SECONDS:
            word = "no_time" if line.split()[0].split("=")[1] not in NO_REBUILD else None
        else:
            word = refresh_catalogue(shared, line, datetime.now(NEW_YORK).date(), seconds)
        if word:
            print(f"catalogue={word}", file=out, flush=True)
        if word not in (None, "rebuilt", "source_withdrawn"):
            # A rebuild that was cut has left only the job's margin: half of it is for this.
            tell_owner(shared, datetime.now(NEW_YORK).date(), min(NOTICE_SECONDS, left() + JOB_MARGIN_SECONDS / 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
