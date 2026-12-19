#!/usr/bin/env python3
"""Replay the choice of music by measure on past nights, through the same code as the night's entry, publishing nothing.

run --max-usd N [--again] DATE... runs the given nights (or those in SOUND_REPLAY_DATES, comma separated) in date order, with
the model. N is a hard total in dollars over all starts of this command: every call's full hold counts against it, and a night
that could not finish inside what is left is not started. It stores one private record per night, with all that the choice was
made from (search lines, short list, the nights beside it, each reader's answers, votes, what was passed over, calls and
tokens), and prints numbers only. A stored night is not asked again, except with --again: then each night is asked afresh under
a key of its own, once for each start and three times at most, so that one can count how often the piece changes.

These records have a kind, a lock and a money total of their own: the nights of replay_music_choice.py are neither read nor
touched here. The month's ceiling is the same one.

offline OUT_FILE DATE... runs nights by arithmetic alone: no model, and nothing is written to the store. export OUT_FILE writes
the stored nights. Both files are readable by the owner only, and stand only outside a git checkout. forget deletes the stored
nights and keeps the sum they held; it refuses while a lock exists. unlock deletes the lock alone, for one that a dead run left
behind. These four refuse to run in GitHub Actions.
"""
from __future__ import annotations

import argparse
import collections
import json
import logging
import os
import secrets
import sys
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import choose_music as night
from scripts import replay_music_choice as old
from src.sound import catalogue, choice, limits, measured_night, roles
from src.state_store import FirestoreStateStore
from src.zeitgeist import run_record
from src.zeitgeist.own_group import run_with_budget
from src.zeitgeist.spend_guard import guard_genai_client

KIND = "soundtrack_measured_replay"
LOCK_ID = f"{KIND}_lock"
# What forget leaves behind: the sum already held, so the total outlives the nights it forgot.
KEPT_ID = f"{KIND}:forgotten"
# The total over all starts. It pays for the 27 nights whose posts are stored, at about 0.18 held for each.
MAX_USD = Decimal("5.00")
AGAIN = 3
# A night in which this many replies were cut off by their output limit stops the run: the limit is too low.
CUT_REPLIES = 2
LINE = "[replay_by_measure] "


def replay_id(day: str, again: int = 0) -> str:
    """The key of a night. The date stands last, where the terms of the private parts look for it."""
    return f"{KIND}:again{again}:{day}" if again else f"{KIND}:{day}"


def _asked(record: Optional[Dict[str, Any]]) -> bool:
    """Whether a night is done and must not run again. One may run again if no call left and it was refused for spend, or if it
    never came to its choice and holds nothing, as a night without an edition does."""
    if record is None:
        return False
    if record.get("sent") or record.get("clean") is False:
        return True
    said = record.get("roles")
    return old._held(record) > 0 if said is None else "spend_refused" not in said.values()


def _stored(store: Any) -> List[Dict[str, Any]]:
    return store.load_run_records(kind=KIND, limit=old.RECORD_LIMIT)


def replay_night(store: Any, deps: Any, made: Any, day: str, history: Sequence[Dict[str, Any]], *, room: Optional[Decimal] = None,
                 again: int = 0, month_usd: Optional[Decimal] = None, keep: bool = True) -> Dict[str, Any]:
    """One night through the night's own by_measure(). Returns its record, which is stored as it goes unless keep is False.

    history holds the replayed nights; the tracks of those before this night are not offered. room is the money left, and
    without it no model is asked. Raises OSError when the record cannot be stored.
    """
    record: Dict[str, Any] = {"record_schema": 1, "kind": KIND, "date": day, "reason": "started", "held_usd": [],
                              **({"again": again} if again else {})}
    one = threading.RLock()  # the readers are asked side by side, and each call is noted

    def save(fields: Any) -> None:
        with one:
            record.update(fields)
            record["written_at"] = datetime.now(timezone.utc).isoformat()
            if keep and not run_record.write_run_record(store, replay_id(day, again), record):
                raise OSError("record not stored")

    def mark_sent() -> None:
        with one:
            save({"sent": record.get("sent", 0) + 1})

    taken = night.withdrawn.checked(store, count_needed=False)
    if "jamendo" in taken.sources:
        save({"reason": "source_withdrawn"})
        return record
    try:
        edition = night.read_edition(store, day)
    except choice.Stop as stop:
        save({"reason": stop.reason})
        return record
    save({"catalogue": f"{made.model} {made.revision}", "month_usd": str(month_usd)})
    guard = client = None
    if room is not None:
        guard = limits.NightGuard(deps.base_guard, lambda holds: save({"held_usd": holds}), room,
                                  call_usd=roles.CALL_USD, night_usd=roles.NIGHT_USD)
        client = guard_genai_client(old._Marking(deps.raw_client, mark_sent), guard, request_timeout_seconds=night.REQUEST_SECONDS)
    seen, began = night.Remembering(None), deps.clock()
    outcome = night.by_measure(store, deps, made, day, edition, history=[r for r in history if not r.get("again")],
                               marks=taken.marks, save=save, seen=seen, client=client)
    save({"title": outcome.title, "clean": guard is None or guard.clean(), "seconds": round(deps.clock() - began, 1),
          **({"error_class": outcome.detail} if outcome.detail else {})})
    if keep:
        run_with_budget(lambda: night.keep_candidates(store, deps, replay_id(day, again), record, seen), night.WRITE_SECONDS,
                        name="candidates")
    return record


def _stop_after(record: Dict[str, Any]) -> Optional[int]:
    """Why the run should not go on after this night, or None."""
    said = list((record.get("roles") or {}).values())
    if record.get("clean") is False:
        return old.STOP_HOLD
    if "spend_refused" in said:
        return old.STOP_REFUSED
    return old.STOP_CUT if said.count("reply_cut") >= CUT_REPLIES else None


def _failed(record: Dict[str, Any]) -> bool:
    said = list((record.get("roles") or {}).values())
    return record.get("reason") == "error" or ("call_failed" in said and "answered" not in said)


def run_replay(store: Any, deps: Any, dates: Sequence[str], *, max_usd: Decimal, now: Callable[[], datetime], again: bool = False,
               max_minutes: Decimal = old.DEFAULT_MINUTES, clock: Callable[[], float] = time.monotonic) -> Dict[str, int]:
    """Replay each date not yet stored, or with again each date once more, within max_usd over all starts. Counts only."""
    counts = {"nights": 0, "calls": 0, "stopped": 0}
    token = secrets.token_hex(8)
    taken = run_record.create_run_record(store, LOCK_ID, {"record_schema": 1, "kind": LOCK_ID, "token": token,
                                                          "written_at": datetime.now(timezone.utc).isoformat()})
    if not taken:
        counts["stopped"] = old.STOP_UNSTORED if taken is None else old.STOP_LOCKED
        return counts

    def ours() -> bool:
        return (store.load_run_record(LOCK_ID) or {}).get("token") == token

    try:
        _replay_nights(store, deps, sorted(dates), max_usd, now, again, max_minutes, clock, counts, ours)
    finally:
        if ours():
            store.delete_run_record(LOCK_ID)
    return counts


def _replay_nights(store: Any, deps: Any, dates: Sequence[str], max_usd: Decimal, now: Callable[[], datetime], again: bool,
                   max_minutes: Decimal, clock: Callable[[], float], counts: Dict[str, int], ours: Callable[[], bool]) -> None:
    began, today, failed = clock(), now().astimezone(night.NEW_YORK).date(), 0
    made = measured_night.whole(catalogue.load(deps.catalogue_store, today=today, model=deps.model, revision=deps.revision))
    for day in dates:
        turn = next((n for n in (range(1, AGAIN + 1) if again else (0,)) if not _asked(store.load_run_record(replay_id(day, n)))), None)
        if turn is None:
            continue
        # Before each night: the time, the lock, and the sum read again.
        stored = _stored(store)
        spent = sum((old._held(record) for record in stored), Decimal("0")) - old._held(store.load_run_record(replay_id(day, turn)) or {})
        room, figure, ceiling = max_usd - spent, old.month_figure(deps.base_guard, today), old.month_ceiling(now())
        stop = (old.STOP_TIME if Decimal(str(clock() - began)) >= max_minutes * 60 else
                old.STOP_LOCKED if not ours() else
                old.STOP_MONTH if figure is None or ceiling is None or figure + max(room, Decimal("0")) > ceiling else
                old.STOP_CAP if room < roles.NIGHT_USD else None)
        if stop is None:
            try:
                record = replay_night(store, deps, made, day, stored, room=room, again=turn, month_usd=figure)
            except OSError:
                stop = old.STOP_UNSTORED
            else:
                counts["nights"] += 1
                counts["calls"] += len(record["held_usd"])
                failed = failed + 1 if _failed(record) else 0
                stop = _stop_after(record) or (old.STOP_FAILED if failed == old.FAILED_IN_A_ROW else None)
        if stop:
            counts["stopped"] = stop
            return


def report_lines(store: Any, days: Sequence[str]) -> List[str]:
    """What is stored of these nights, as numbers and fixed codes only, so that no text can leave."""
    records = [record for record in _stored(store) if record.get("date") in days]

    def code(text: Any) -> str:
        return text if isinstance(text, str) and choice.CODE.fullmatch(text) else "other"

    def told(name: str, found: Sequence[Any]) -> str:
        counted = collections.Counter(map(code, found))
        return f"{LINE}{name} " + (" ".join(f"{one}={counted[one]}" for one in sorted(counted)) or "none")

    def tokens(call: str) -> int:
        return max((count for record in records for count in [(record.get("output_tokens") or {}).get(call)] if type(count) is int), default=0)

    first = {record["date"]: record for record in records if not record.get("again")}
    pairs = [(first[record["date"]], record) for record in records if record.get("again") and record["date"] in first]
    same = sum(one.get("track_id") is not None and one.get("track_id") == two.get("track_id") for one, two in pairs)
    return [told("ended", [record.get("reason") for record in records]),
            told("chosen_by", [record["chosen_by"] for record in records if record.get("chosen_by")]),
            told("calls_said", [said for record in records for said in (record.get("roles") or {}).values()]),
            f"{LINE}again={len(pairs)} same_piece={same}",
            f"{LINE}largest_reply_tokens searcher={tokens('1')} readers={max(tokens(call) for call in '234')}"]


def export_rows(store: Any) -> List[Dict[str, Any]]:
    return sorted((record for record in _stored(store) if record.get("run_id") != KEPT_ID),
                  key=lambda record: (str(record.get("date")), record.get("again") or 0))


def offline_rows(store: Any, deps: Any, dates: Sequence[str], today: date) -> List[Dict[str, Any]]:
    """The nights by arithmetic alone, in date order. Nothing is written to the store."""
    made = measured_night.whole(catalogue.load(deps.catalogue_store, today=today, model=deps.model, revision=deps.revision))
    rows: List[Dict[str, Any]] = []
    for day in sorted(dates):
        rows.append(replay_night(store, deps, made, day, rows, keep=False))
    return rows


def forget(store: Any, parts: Any = None) -> int:
    """Delete the stored nights, but keep one record with the sum they held. A night's private part goes before it.

    Raises Refused while a lock exists, and OSError, with nothing deleted, when the sum could not be kept."""
    if store.load_run_record(LOCK_ID) is not None:
        raise old.Refused(old.REFUSE_LOCKED)
    records = _stored(store)
    total = sum((old._held(record) for record in records), Decimal("0"))
    if not run_record.write_run_record(store, KEPT_ID, {
            "record_schema": 1, "kind": KIND, "date": "forgotten", "reason": "forgotten", "held_usd": [str(total)],
            "written_at": datetime.now(timezone.utc).isoformat()}):
        raise OSError("the kept sum was not stored")
    keys = [record["run_id"] for record in records if record["run_id"] != KEPT_ID]
    for key in keys:
        if parts is not None:
            parts.delete(key)
        store.delete_run_record(key)
    return len(keys)


# the command


def _cap(text: str) -> Decimal:
    try:
        cap = Decimal(text)
    except ArithmeticError:
        raise old.Refused(old.REFUSE_CAP) from None
    if not cap.is_finite() or not 0 < cap <= MAX_USD:
        raise old.Refused(old.REFUSE_CAP)
    return cap


def _days(given: Sequence[str]) -> List[str]:
    days = old._dates(given)
    if days is None:
        raise old.Refused(old.REFUSE_DATES)
    return days


def _firestore() -> Any:
    store = old._store()
    if not isinstance(store, FirestoreStateStore):  # only the shared store keeps the total across starts
        raise old.Refused(old.REFUSE_STORE)
    return store


def _deps(store: Any) -> Any:
    try:
        return night.measured_deps(store)
    except choice.Stop:
        raise old.Refused(old.REFUSE_MODEL) from None


def _out(text: str) -> Path:
    out = Path(text).expanduser().resolve()
    if old._inside_git_checkout(out.parent):
        raise old.Refused(old.REFUSE_CHECKOUT)
    if out.exists():
        raise old.Refused(old.REFUSE_EXISTS)
    return out


def _command(args: argparse.Namespace) -> Tuple[List[str], int]:
    if args.mode != "run" and os.environ.get("GITHUB_ACTIONS"):
        raise old.Refused(old.REFUSE_ACTIONS)
    if args.mode == "run":
        cap, days = _cap(args.max_usd), _days(args.dates)
        store = _firestore()
        deps = _deps(store)
        if deps.raw_client is None or deps.base_guard is None:
            raise old.Refused(old.REFUSE_CLIENT)
        counts = run_replay(store, deps, days, max_usd=cap, again=args.again, now=lambda: datetime.now(night.NEW_YORK))
        stopped = counts["stopped"]
        code = 3 if stopped in (old.STOP_UNSTORED, old.STOP_HOLD, old.STOP_LOCKED) else 1 if stopped else 0
        return [LINE + " ".join(f"{name}={count}" for name, count in counts.items()), *report_lines(store, days)], code
    if args.mode == "unlock":
        store = old._store()
        found = store.load_run_record(LOCK_ID) is not None
        store.delete_run_record(LOCK_ID)
        return [f"{LINE}unlocked={int(found)}"], 0
    if args.mode == "forget":
        store = _firestore()
        return [f"{LINE}forgotten={forget(store, night.candidate_store(store))}"], 0
    out = _out(args.out_file)
    if args.mode == "offline":
        days, store = _days(args.dates), _firestore()
        rows = offline_rows(store, _deps(store), days, datetime.now(night.NEW_YORK).date())
    else:
        rows = export_rows(_firestore())
    old._write_private(out, json.dumps(rows, indent=2, sort_keys=True) + "\n")
    return [f"{LINE}nights={len(rows)}"], 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    runner = modes.add_parser("run")
    runner.add_argument("--max-usd", required=True)
    runner.add_argument("--again", action="store_true")
    runner.add_argument("dates", nargs="*")
    without_model = modes.add_parser("offline")
    without_model.add_argument("out_file")
    without_model.add_argument("dates", nargs="+")
    modes.add_parser("export").add_argument("out_file")
    modes.add_parser("forget")
    modes.add_parser("unlock")
    args = parser.parse_args(argv)
    # Library prints and log records can carry private text; none of it leaves this process.
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            try:
                lines, code = _command(args)
            except old.Refused as refused:
                lines, code = [f"{LINE}refused={refused.code}"], 2
            except BaseException:
                lines, code = [f"{LINE}failed=1"], 3
    finally:
        logging.disable(logging.NOTSET)
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
