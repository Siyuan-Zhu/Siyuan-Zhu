#!/usr/bin/env python3
"""Ask the three music readers again, with a chosen model, on title lists that stored practice evenings already made, publishing nothing.

The night model (src/sound/roles.py MODEL) made each list and its first votes. This asks the same readers once more with another model
(gemini-4-hydrogen or gemini-4-neon), on the same titles, beside the same evenings, so that the two can be compared on the same lists.
No searcher is asked: the titles are those that the stored record names (titles_named), the first look first, and the second look only
when the stored evening had one.

run --max-usd N --model M ID... reads the practice record of each evening (soundtrack_measured_practice, as replay_by_measure.py stores it),
asks its readers, decides with the night's own arithmetic and stores one private record per evening under music_revote:MODEL:ID. A stored
evening is never asked again. N is a hard total in dollars over all starts of this command and all models: an evening is started only when
the full hold of every call it may make fits in what is left, and each call's hold is saved before the call goes out. The choice of an
evening is the first title of the decided order that its stored record did not list as refused by the checks of its tracks, or "none". A
call that the spend policy does not allow for the model is refused before it goes out and is never asked of another model; the run stops
at the first evening where that happened. Prints numbers and codes only.

export OUT_FILE --model M writes {evening: {model, choice, order, counts}} for the revoted evenings of one model. It writes a file that
only the owner can read, only outside a git checkout, and refuses in GitHub Actions.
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
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_UP, Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import choose_music as night
from scripts import replay_by_measure as rm
from scripts import replay_music_choice as old
from src.sound import choice, limits, measured, roles
from src.sound.measured import Night
from src.zeitgeist import run_record
from src.zeitgeist.model_choice import HYDROGEN, NEON
from src.zeitgeist.spend_guard import GEMINI_4 as TERMS
from src.zeitgeist.spend_guard import guard_genai_client

KIND = "music_revote"
LOCK_ID = f"{KIND}_lock"
LINE = "[revote_music] "
# The two models that may vote. A Flash vote would be the night's own and would spoil the comparison.
MODELS = (HYDROGEN, NEON)
# The total over all starts, in dollars.
MAX_USD = Decimal("2.00")
# The refusal code for a model outside MODELS (the codes of old.REFUSE_* end at 10).
REFUSE_VOTER = 11
# What a reader's prompt may count at most, in tokens, for the limit of one call (a full night of three evenings counts about 6,000).
READER_TOKENS = 8000


def revote_id(model: str, day: str) -> str:
    """The key of an evening. The evening's id stands last, where the terms of the private parts look for it."""
    return f"{KIND}:{model}:{day}"


def call_limit(model: str) -> Decimal:
    """What one reader call may hold at most with this model: the guard's own arithmetic for a prompt of READER_TOKENS and the
    whole output, at the model's own rates, plus the 10% that the guard may add to a price."""
    terms = TERMS[model]
    hold = ((READER_TOKENS + terms.prompt_allowance_tokens) * Decimal(terms.input_usd_per_million)
            + roles.TOKENS * Decimal(terms.output_usd_per_million)) / 1000000
    return (hold * Decimal("1.1")).quantize(Decimal("0.0001"), rounding=ROUND_UP)


# what is read of the stored evening


@dataclass(frozen=True)
class Source:
    """What an evening is asked on: tonight, the evenings beside it, the titles of each look, and the titles its tracks refused."""

    night: Night
    beside: List[Night]
    first: List[str]
    second: List[str]
    refused: Set[str]


def _looks(named: List[str], ranking: Any, looks: Any) -> int:
    """How many of the named titles belong to the first look, from the places in the ranking. Raises Stop when the record and its
    ranking do not tell the same: a take-down may have shortened the titles."""
    places: Dict[int, bool] = {}
    for item in ranking if isinstance(ranking, list) else ():
        parts = item.get("parts") if isinstance(item, dict) else None
        place = parts.get("named_place") if isinstance(parts, dict) else None
        if type(place) is int:
            places[place] = parts.get("look") == 2
    first = sum(not again for again in places.values())
    if (sorted(places) != list(range(1, len(named) + 1)) or any(again != (place > first) for place, again in places.items())
            or (looks == 2) != (first < len(named))):
        raise choice.Stop("record_changed")
    return first


def _taken(record: Mapping[str, Any], named: Sequence[str]) -> Optional[str]:
    """The title that the stored evening took, found by its place in the ranking; None when it took none of the named titles."""
    if record.get("reason") != "chosen":
        return None
    for item in record.get("ranking") or ():
        if isinstance(item, dict) and item.get("n") == record.get("place"):
            place = (item.get("parts") or {}).get("named_place")
            return named[place - 1] if type(place) is int and 1 <= place <= len(named) else None
    return None


def read_source(store: Any, day: str, evenings: Mapping[str, Night]) -> Source:
    """The evening as its practice record tells it, with the same nights that the practice path used. Raises Stop with the code of
    what is missing; nothing is asked then."""
    record = store.load_run_record(rm.replay_id(day, 0, True))
    if not isinstance(record, dict):
        raise choice.Stop("no_practice_record")
    named = record.get("titles_named")
    if not isinstance(named, list) or not all(isinstance(title, str) for title in named):
        raise choice.Stop("record_changed")
    if not named:
        raise choice.Stop("no_titles")
    beside = record.get("nights_beside")
    if not isinstance(beside, list) or not all(isinstance(one, str) for one in beside):
        raise choice.Stop("record_changed")
    if not beside:
        raise choice.Stop("no_other_nights")
    if day not in evenings or any(one not in evenings for one in beside):
        raise choice.Stop("no_evening")
    if len(beside) > roles.RIVALS:
        raise choice.Stop("record_changed")
    first = _looks(named, record.get("ranking"), record.get("looks"))
    refused = {row["title"] for row in record.get("refusals") or () if isinstance(row, dict) and isinstance(row.get("title"), str) and row["title"]}
    return Source(evenings[day], [evenings[one] for one in beside], named[:first], named[first:], refused - {_taken(record, named)})


# the money


def _stored(store: Any) -> List[Dict[str, Any]]:
    return [record for record in store.load_run_records(kind=KIND, limit=old.RECORD_LIMIT) if record.get("run_id") != LOCK_ID]


def counted(store: Any) -> Decimal:
    """What the stored evenings count: every hold in full, over all models."""
    return sum((old._held(record) for record in _stored(store)), Decimal("0"))


# one evening


def _write(store: Any, model: str, day: str, fields: Mapping[str, Any]) -> Dict[str, Any]:
    """A record of an evening that was not asked, with the reason. Raises OSError when it cannot be stored."""
    record = {"record_schema": 1, "kind": KIND, "model": model, "date": day, "held_usd": [], **fields,
              "written_at": datetime.now(timezone.utc).isoformat()}
    if not run_record.write_run_record(store, revote_id(model, day), record):
        raise OSError("record not stored")
    return record


def _decided(source: Source, asked: roles.Asked, votes: Mapping[str, Any], again: Mapping[str, Any], reader: Any):
    """The decision of the night's own arithmetic on these votes: the order of the places, those that a reader refused, the counts."""
    every = source.first + source.second
    repeats = {n for n, title in enumerate(every) if measured.repeats(title, source.night, reader)}
    both = [(votes.get(one), again.get(two)) for one, two in zip(roles.READERS, roles.AGAIN_READERS)]
    cast = [(one or [roles.Vote()] * len(source.first)) + (two or [roles.Vote()] * len(source.second)) for one, two in both if one or two]
    order, refused, counts = roles.decide(cast, len(every), repeats, {n for n in asked.vetoed if n < len(every)})
    return order, refused, counts, bool(cast or asked.vetoed)


def revote_evening(store: Any, deps: Any, model: str, day: str, source: Source, room: Decimal) -> Dict[str, Any]:
    """One evening: its readers asked with this model, its record stored as it goes. Returns the record.

    room is the money left of the total. Raises OSError when the record cannot be stored."""
    every = source.first + source.second
    record: Dict[str, Any] = {"record_schema": 1, "kind": KIND, "model": model, "date": day, "reason": "started", "held_usd": []}
    one = threading.RLock()  # the readers are asked side by side, and each call is noted

    def save(fields: Any) -> None:
        with one:
            record.update(fields)
            record["written_at"] = datetime.now(timezone.utc).isoformat()
            if not run_record.write_run_record(store, revote_id(model, day), record):
                raise OSError("record not stored")

    def mark_sent() -> None:
        with one:
            save({"sent": record.get("sent", 0) + 1})

    calls = len(roles.READERS) * (2 if source.second else 1)
    limit = call_limit(model)
    save({"first_look": len(source.first), "second_look": len(source.second)})
    guard = limits.NightGuard(deps.base_guard, lambda holds: save({"held_usd": holds}), room, call_usd=(limit,) * calls, night_usd=limit * calls)
    client = guard_genai_client(old._Marking(deps.raw_client, mark_sent), guard, request_timeout_seconds=night.REQUEST_SECONDS)
    asked = roles.Asked(client, voter=model)
    votes: Dict[str, Any] = {}
    again: Dict[str, Any] = {}
    try:
        votes = asked.votes(source.night, source.beside, source.first)
        if source.second:
            again = asked.votes(source.night, source.beside, source.second, again=True, first=len(source.first) + 1)
    except Exception:  # a fault around the votes leaves what was answered
        asked.said.update({name: "error" for name in (*roles.READERS, *roles.AGAIN_READERS) if name not in asked.said})
    order, refused, counts, heard = _decided(source, asked, votes, again, deps.reader)
    reason = "spend_refused" if "spend_refused" in asked.said.values() else "revoted" if heard else "no_votes"
    placed = [every[n] for n in order] if reason == "revoted" else []
    save({"reason": reason, "choice": next((title for title in placed if title not in source.refused), "none"), "order": placed,
          "refused_by_readers": [every[n] for n in refused] if placed else [],
          "counts": [{"title": title, **count} for title, count in zip(every, counts)] if placed else [],
          "reader_answers": asked.answers, "roles": dict(asked.said), **{name: dict(used) for name, used in asked.used.items()},
          **({"refused_calls": dict(asked.refused)} if asked.refused else {}),
          "cost_usd": [str(cost) for cost in guard.costs()], "clean": guard.clean()})
    return record


# the run


def _stop_after(record: Mapping[str, Any]) -> Optional[int]:
    """Why the run should not go on after this evening, or None. One call that the guard refused is enough: the evening is stored
    and never asked again, so more of them would spoil the comparison."""
    said = list((record.get("roles") or {}).values())
    if record.get("clean") is False:
        return old.STOP_HOLD
    if "spend_refused" in said:
        return old.STOP_REFUSED
    return old.STOP_CUT if said.count("reply_cut") >= rm.CUT_REPLIES else None


def _unanswered(record: Mapping[str, Any]) -> bool:
    return "answered" not in (record.get("roles") or {}).values()


def run_revote(store: Any, deps: Any, model: str, days: Sequence[str], *, max_usd: Decimal, now: Callable[[], datetime],
               max_minutes: Decimal = old.DEFAULT_MINUTES, clock: Callable[[], float] = time.monotonic) -> Dict[str, int]:
    """Ask each evening not yet stored, within max_usd over all starts and all models. Counts only."""
    if model not in MODELS:
        raise ValueError("a model that may not vote")
    counts = {"evenings": 0, "calls": 0, "stopped": 0}
    token = secrets.token_hex(8)
    taken = run_record.create_run_record(store, LOCK_ID, {"record_schema": 1, "kind": LOCK_ID, "token": token,
                                                          "written_at": datetime.now(timezone.utc).isoformat()})
    if not taken:
        counts["stopped"] = old.STOP_UNSTORED if taken is None else old.STOP_LOCKED
        return counts

    def ours() -> bool:
        return (store.load_run_record(LOCK_ID) or {}).get("token") == token

    try:
        _revote_evenings(store, deps, model, sorted(days), max_usd, now, max_minutes, clock, counts, ours)
    finally:
        if ours():
            store.delete_run_record(LOCK_ID)
    return counts


def _revote_evenings(store: Any, deps: Any, model: str, days: Sequence[str], max_usd: Decimal, now: Callable[[], datetime],
                     max_minutes: Decimal, clock: Callable[[], float], counts: Dict[str, int], ours: Callable[[], bool]) -> None:
    began, today, failed, evenings = clock(), now().astimezone(night.NEW_YORK).date(), 0, rm.practice_evenings(store)
    for day in days:
        if store.load_run_record(revote_id(model, day)) is not None:
            continue
        try:
            source = read_source(store, day, evenings)
        except choice.Stop as stop:
            try:
                _write(store, model, day, {"reason": stop.reason})
            except OSError:
                counts["stopped"] = old.STOP_UNSTORED
                return
            continue
        # The most that this evening may hold, as one: it is not started when that does not fit, so that no evening is cut short.
        needed = call_limit(model) * len(roles.READERS) * (2 if source.second else 1)
        room = max_usd - counted(store)
        figure, ceiling = old.month_figure(deps.base_guard, today), old.month_ceiling(now())
        stop = (old.STOP_TIME if Decimal(str(clock() - began)) >= max_minutes * 60 else
                old.STOP_LOCKED if not ours() else
                old.STOP_MONTH if figure is None or ceiling is None or figure + min(max(room, Decimal("0")), needed) > ceiling else
                old.STOP_CAP if room < needed else None)
        if stop is None:
            try:
                record = revote_evening(store, deps, model, day, source, room)
            except OSError:
                stop = old.STOP_UNSTORED
            else:
                counts["evenings"] += 1
                counts["calls"] += len(record["held_usd"])
                failed = failed + 1 if _unanswered(record) else 0
                stop = _stop_after(record) or (old.STOP_FAILED if failed == old.FAILED_IN_A_ROW else None)
        if stop:
            counts["stopped"] = stop
            return


def report_lines(store: Any, days: Sequence[str], model: str) -> List[str]:
    """What is stored of these evenings, as numbers and fixed codes only, so that no text can leave."""
    records = [record for record in _stored(store) if record.get("model") == model and record.get("date") in days]

    def code(text: Any) -> str:
        return text if isinstance(text, str) and choice.CODE.fullmatch(text) else "other"

    def told(name: str, found: Sequence[Any]) -> str:
        said = collections.Counter(map(code, found))
        return f"{LINE}{name} " + (" ".join(f"{one}={said[one]}" for one in sorted(said)) or "none")

    tokens = max((count for record in records for count in (record.get("output_tokens") or {}).values() if type(count) is int), default=0)
    chose = sum(record.get("choice") not in (None, "none") for record in records)
    return [told("ended", [record.get("reason") for record in records]),
            told("calls_said", [said for record in records for said in (record.get("roles") or {}).values()]),
            f"{LINE}chose={chose} none={sum(record.get('choice') == 'none' for record in records)}",
            f"{LINE}largest_reply_tokens readers={tokens}"]


def export_rows(store: Any, model: str) -> Dict[str, Dict[str, Any]]:
    """The revoted evenings of one model, by evening: what a local scorer needs to deal reader sheets."""
    return {record["date"]: {name: record.get(name) for name in ("model", "choice", "order", "counts")}
            for record in sorted(_stored(store), key=lambda record: str(record.get("date")))
            if record.get("model") == model and record.get("reason") == "revoted"}


# the command


def _model(text: str) -> str:
    if text not in MODELS:
        raise old.Refused(REFUSE_VOTER)
    return text


def _cap(text: str) -> Decimal:
    try:
        cap = Decimal(text)
    except ArithmeticError:
        raise old.Refused(old.REFUSE_CAP) from None
    if not cap.is_finite() or not 0 < cap <= MAX_USD:
        raise old.Refused(old.REFUSE_CAP)
    return cap


def _command(args: argparse.Namespace) -> Tuple[List[str], int]:
    if args.mode != "run" and os.environ.get("GITHUB_ACTIONS"):
        raise old.Refused(old.REFUSE_ACTIONS)
    model = _model(args.model)
    if args.mode == "export":
        out = rm._out(args.out_file)
        rows = export_rows(rm._firestore(), model)
        old._write_private(out, json.dumps(rows, indent=2, sort_keys=True) + "\n")
        return [f"{LINE}evenings={len(rows)}"], 0
    cap, days = _cap(args.max_usd), rm._evenings(args.dates)
    store = rm._firestore()
    deps = rm._deps(store)
    if deps.raw_client is None or deps.base_guard is None:
        raise old.Refused(old.REFUSE_CLIENT)
    counts = run_revote(store, deps, model, days, max_usd=cap, now=lambda: datetime.now(night.NEW_YORK))
    stopped = counts["stopped"]
    code = 3 if stopped in (old.STOP_UNSTORED, old.STOP_HOLD, old.STOP_LOCKED) else 1 if stopped else 0
    return [LINE + " ".join(f"{name}={count}" for name, count in counts.items()), *report_lines(store, days, model)], code


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    runner = modes.add_parser("run")
    runner.add_argument("--max-usd", required=True)
    runner.add_argument("--model", required=True)
    runner.add_argument("dates", nargs="*")
    export = modes.add_parser("export")
    export.add_argument("--model", required=True)
    export.add_argument("out_file")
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
