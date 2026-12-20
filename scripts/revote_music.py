#!/usr/bin/env python3
"""Ask the three music readers again, with a chosen model, on title lists that stored practice evenings already made, publishing nothing.

The night model (src/sound/roles.py MODEL) made each list and its first votes. This asks the same readers once more with another model
(gemini-4-hydrogen or gemini-4-neon), on the same titles, beside the same evenings, so that the two can be compared on the same lists.
No searcher is asked: the titles are those that the stored record names (titles_named), the first look first, and the second look only
when the stored evening had one.

run --max-usd N --model M ID... reads the practice record of each evening (soundtrack_measured_practice, as replay_by_measure.py stores it),
asks its readers, decides with the night's own arithmetic and stores one private record per evening under music_revote:MODEL:ID. The record
holds places (numbers from 0 into the practice record's titles_named), counts and a vote code for each reader and place: no title, no
quote, no reader text, so that a take-down of the practice record reaches all that there is of a title. An evening is not asked again
once a call was sent, a hold was written or its holds did not settle; an evening that stopped before that is moved to a key of its own
(music_revote:MODEL:triedN:ID) and may be asked afresh. N is a hard total in dollars over all starts of this command and all models, and a sum of it is
kept apart from the records: an evening is started only when the full hold of every call it may make fits in what is left, and each
call's hold is saved before the call goes out. A call that the spend policy or our own limits refuse is never asked of another model;
the run stops at the first evening where that happened. Prints numbers and codes only.

A title of the stored evening is taken (the title the practice walk chose), refused (its tracks failed a check in the walk, or its
score is under the floor) or unchecked (the walk never reached it). The choice of an evening is the first title of the decided order that
is taken or not refused, or "none"; choice_checked says whether it is the taken one, the only one whose tracks are known to pass.

dry --model M ID... counts the tokens of the reader prompts that run would send, with the model's own count function, and sends no
generate call. export OUT_FILE --model M writes {evening: {model, choice, order, counts, readers_heard, choice_checked, thinking_level}}
with the titles read from the current practice record (thinking_level is the level the spend policy gave the model at the revote, or null).
An evening is left out when its practice record is gone, is not the one that was revoted (another time, another list of titles) or
has another floor, and export prints how many were left out and why. unlock deletes this script's lock record alone. export, dry and unlock refuse in GitHub Actions;
export writes a file that only the owner can read, only outside a git checkout.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import logging
import os
import re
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
from typing import Any, Callable, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import choose_music as night
from scripts import replay_by_measure as rm
from scripts import replay_music_choice as old
from src.sound import choice, limits, measured, measured_night, roles
from src.sound.measured import Night
from src.zeitgeist import run_record
from src.zeitgeist.model_choice import HYDROGEN, NEON
from src.zeitgeist.spend_guard import GEMINI_4 as TERMS
from src.zeitgeist.spend_guard import guard_genai_client

KIND = "music_revote"
LOCK_ID = f"{KIND}_lock"
# The sum of the total, kept apart: the records of the evenings may be pruned, the total may not start again.
KEPT_ID = f"{KIND}:total"
LINE = "[revote_music] "
# The two models that may vote. A Flash vote would be the night's own and would spoil the comparison.
MODELS = (HYDROGEN, NEON)
# The total over all starts, in dollars.
MAX_USD = Decimal("2.00")
# The refusal code for a model outside MODELS (the codes of old.REFUSE_* end at 10).
REFUSE_VOTER = 11
# Why a run stopped, after the codes of old.STOP_*: all of Jamendo is withdrawn.
STOP_WITHDRAWN = 10
STOP_WORDS = {old.STOP_CAP: "cap", old.STOP_UNSTORED: "record_not_stored", old.STOP_HOLD: "hold_not_settled", old.STOP_LOCKED: "locked",
              old.STOP_REFUSED: "call_refused", old.STOP_FAILED: "readers_failed",
              old.STOP_MONTH: "month_ceiling", old.STOP_TIME: "time", STOP_WITHDRAWN: "jamendo_withdrawn"}
# A lock that is younger than the run's own time limit and this margin may belong to a run that is still spending: unlock refuses it.
REFUSE_FRESH_LOCK = 12
LOCK_MARGIN_MINUTES = 15
# A Gemini 4 model counts its thinking inside the output limit, and its policy starts at 4,000 tokens: the readers get all of it.
VOTER_TOKENS = 4000
# What a reader's prompt may count at most, in tokens, for the limit of one call (a full night of three evenings counts about 6,000).
READER_TOKENS = 8000
# What a call that was refused before it went out may say: the guard's refusal, our own limits, and a fault around the votes.
REFUSALS = ("spend_refused", "month_limit", "call_limit", "error", "record_unreadable")
# What a call of the night says when it never went out: the second look's readers were not asked, or were refused before they were.
NOT_SENT = ("no_time", "no_money", "no_client", "no_titles", "no_other_nights", "error", "spend_refused", "month_limit", "call_limit", "record_unreadable")
# What the practice record says before its walk was done.
UNFINISHED = ("started", "error")


def revote_id(model: str, day: str) -> str:
    """The key of an evening. The evening's id stands last, where the terms of the private parts look for it."""
    return f"{KIND}:{model}:{day}"


def _hold(model: str, tokens: int) -> Decimal:
    """What the guard holds for one reader call that counts this many input tokens: the count and its allowance, and all the output."""
    terms = TERMS[model]
    return ((tokens + terms.prompt_allowance_tokens) * Decimal(terms.input_usd_per_million)
            + VOTER_TOKENS * Decimal(terms.output_usd_per_million)) / 1000000


def call_limit(model: str) -> Decimal:
    """What one reader call may hold at most with this model: the guard's own arithmetic for a prompt of READER_TOKENS and the
    whole output, at the model's own rates, plus the 10% that the guard may add to a price."""
    return (_hold(model, READER_TOKENS) * Decimal("1.1")).quantize(Decimal("0.0001"), rounding=ROUND_UP)


# what is read of the stored evening


@dataclass(frozen=True)
class Source:
    """What an evening is asked on: tonight, the evenings beside it, the titles of each look, the place of the title that was taken
    and the places of those that were refused."""

    night: Night
    beside: List[Night]
    first: List[str]
    second: List[str]
    taken: Optional[int]
    refused: FrozenSet[int]
    # Whether the night sent the calls of its second look; if it did not, those titles were never voted and are not voted here.
    second_asked: bool
    # Which practice record this was read from: its run id and time and a hash of its list of titles (never the titles).
    practice: Mapping[str, Any]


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


def _taken(record: Mapping[str, Any], size: int) -> Optional[int]:
    """The place (from 0) of the title that the stored evening took, found by its place in the ranking; None when it took none of
    the named titles."""
    if record.get("reason") != "chosen":
        return None
    for item in record.get("ranking") or ():
        if isinstance(item, dict) and item.get("n") == record.get("place"):
            place = (item.get("parts") or {}).get("named_place")
            return place - 1 if type(place) is int and 1 <= place <= size else None
    return None


def _refused(record: Mapping[str, Any], named: Sequence[str]) -> set:
    """The places of the titles whose tracks failed a check in the walk, and of those whose score is under the floor, which the walk
    would have refused had it come to them."""
    found = {named.index(row["title"]) for row in record["refusals"] if isinstance(row, dict) and row.get("title") in named}
    if measured.FLOOR is not None:
        for item in record.get("ranking") or ():
            place = (item.get("parts") or {}).get("named_place") if isinstance(item, dict) else None
            if type(place) is int and 1 <= place <= len(named) and item.get("score") is not None and item["score"] < measured.FLOOR:
                found.add(place - 1)
    return found


def read_source(store: Any, day: str, evenings: Mapping[str, Night]) -> Source:
    """The evening as its practice record tells it, with the same nights that the practice path used. Raises Stop with the code of
    what is missing or cannot be trusted; nothing is asked then."""
    record = store.load_run_record(rm.replay_id(day, 0, True))
    if not isinstance(record, dict):
        raise choice.Stop("no_practice_record")
    if (record.get("reason") in (None, *UNFINISHED) or not isinstance(record.get("refusals"), list)
            or not isinstance(record.get("passed_over"), dict) or not isinstance(record.get("roles"), dict)):
        raise choice.Stop("practice_unfinished")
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
    # The walk keeps only so many refusals: a list that is full, or that holds fewer than the walk counted, is cut.
    if len(record["refusals"]) >= measured_night.KEEP or sum(n for n in record["passed_over"].values() if type(n) is int) > len(record["refusals"]):
        raise choice.Stop("refusals_cut")
    first = _looks(named, record.get("ranking"), record.get("looks"))
    taken = _taken(record, len(named))
    asked = bool(named[first:]) and any(record["roles"].get(name) not in (None, *NOT_SENT) for name in roles.AGAIN_READERS)
    return Source(evenings[day], [evenings[one] for one in beside], named[:first], named[first:], taken,
                  frozenset(_refused(record, named) - {taken}), asked, fingerprint(record))


def fingerprint(record: Mapping[str, Any]) -> Dict[str, Any]:
    """What identifies the practice record that was read, without a title: a practice run that was forgotten and made again has
    another time, and a title that a take-down changed has another hash. (Its run id is the same for every run of an evening.)"""
    titles = json.dumps(record.get("titles_named"), ensure_ascii=False).encode("utf-8")
    return {"written_at": record.get("written_at"), "list_sha256": hashlib.sha256(titles).hexdigest()}


def reader_prompts(source: Source) -> List[str]:
    """The prompt of each reader call that an evening would send, as votes() sends it."""
    found: List[str] = []
    for titles, names in ((source.first, roles.READERS), (source.second if source.second_asked else [], roles.AGAIN_READERS)):
        for role in names if titles else ():
            nights, places = roles.sheet(source.night, source.beside, titles, role)
            found.append(roles.reader_prompt(nights, [titles[n] for n in places]))
    return found


# the money


def _moved(record: Mapping[str, Any]) -> bool:
    """Whether a record is an evening that was moved aside (music_revote:MODEL:triedN:ID)."""
    return re.fullmatch(KIND + r":[^:]+:tried\d+:.+", str(record.get("run_id"))) is not None


def _evenings(store: Any) -> List[Dict[str, Any]]:
    """Every record of an evening, those moved aside too: not the lock or the kept sum. What counts toward the total."""
    return [record for record in store.load_run_records(kind=KIND, limit=old.RECORD_LIMIT) if record.get("run_id") not in (LOCK_ID, KEPT_ID)]


def _stored(store: Any) -> List[Dict[str, Any]]:
    """The records of the evenings as they stand (for the report and the export): not those moved aside. Their money still counts."""
    return [record for record in _evenings(store) if not _moved(record)]


def _by_evening(store: Any) -> Dict[str, Decimal]:
    """What each evening counts, every hold in full: the larger of its stored record and what the kept sum has of it."""
    kept = (store.load_run_record(KEPT_ID) or {}).get("parts")
    found = {str(key): Decimal(str(value)) for key, value in kept.items()} if isinstance(kept, dict) else {}
    for record in _evenings(store):
        found[record["run_id"]] = max(old._held(record), found.get(record["run_id"], Decimal("0")))
    return found


def counted(store: Any) -> Decimal:
    """What the evenings count over all models, an evening that was pruned from the store still with the sum that was kept of it."""
    return sum(_by_evening(store).values(), Decimal("0"))


def _keep_total(store: Any) -> None:
    """Store the sum of each evening, with a time of today. Raises OSError when it cannot be stored."""
    parts = _by_evening(store)
    if not run_record.write_run_record(store, KEPT_ID, {"record_schema": 1, "kind": KIND, "date": "total", "reason": "total",
                                                         "held_usd": [str(sum(parts.values(), Decimal("0")))],
                                                         "parts": {key: str(value) for key, value in parts.items()},
                                                         "written_at": datetime.now(timezone.utc).isoformat()}):
        raise OSError("the sum was not stored")


# one evening


def _blocks(record: Mapping[str, Any]) -> bool:
    """Whether a stored evening is not asked again: a call was sent, a hold was written, or the holds did not settle."""
    return bool(record.get("sent") or record.get("held_usd") or record.get("clean") is False)


def _start_over(store: Any, model: str, day: str, before: Optional[Mapping[str, Any]], reason: Optional[str] = None) -> None:
    """Move an evening that sent nothing and held nothing to a key of its own (the evening's id still last), so that it is asked
    afresh. One that would only be written again with the same reason stays where it is. Raises OSError."""
    if before is None or before.get("reason") == reason:
        return
    number = 1
    while store.load_run_record(f"{KIND}:{model}:tried{number}:{day}") is not None:
        number += 1
    if not run_record.write_run_record(store, f"{KIND}:{model}:tried{number}:{day}", dict(before)):
        raise OSError("record not stored")


def _write(store: Any, model: str, day: str, fields: Mapping[str, Any]) -> None:
    """A record of an evening that was not asked, with the reason. Raises OSError when it cannot be stored."""
    record = {"record_schema": 1, "kind": KIND, "model": model, "date": day, "held_usd": [], **fields,
              "written_at": datetime.now(timezone.utc).isoformat()}
    if not run_record.write_run_record(store, revote_id(model, day), record):
        raise OSError("record not stored")


def _code(row: Mapping[str, Any]) -> str:
    return "unanswered" if row.get("night") == "unanswered" else "unfit" if row.get("unfit") else row.get("counts") or "none"


def _votes_kept(answers: Mapping[str, Sequence[Mapping[str, Any]]]) -> Dict[str, List[Dict[str, Any]]]:
    """What each reader said, as a code for each place: never a quote or any text of the reader."""
    return {role: [{"place": row["title_number"] - 1, "vote": _code(row)} for row in rows] for role, rows in answers.items()}


def _decided(source: Source, asked: roles.Asked, votes: Mapping[str, Any], again: Mapping[str, Any], reader: Any):
    """The decision of the night's own arithmetic on these votes: the order of the places, those that a reader refused, the counts."""
    every = source.first + source.second
    repeats = {n for n, title in enumerate(every) if measured.repeats(title, source.night, reader)}
    both = [(votes.get(one), again.get(two)) for one, two in zip(roles.READERS, roles.AGAIN_READERS)]
    cast = [(one or [roles.Vote()] * len(source.first)) + (two or [roles.Vote()] * len(source.second)) for one, two in both if one or two]
    order, refused, counts = roles.decide(cast, len(every), repeats, {n for n in asked.vetoed if n < len(every)})
    return order, refused, counts


def _refusal(said: Mapping[str, str], names: Sequence[str]) -> Optional[str]:
    return next((said[name] for name in names if said.get(name) in REFUSALS), None)


def _thinking_level(guard: Any, model: str) -> Optional[str]:
    """The thinking level that the spend policy gives this model, read without writing; None when it cannot be read."""
    return limits._look(guard, lambda document: document["providers"]["gemini"]["request_limits"][f"generate_content:{model}"]["thinking_level"], None)


def revote_evening(store: Any, deps: Any, model: str, day: str, source: Source, room: Decimal, ours: Callable[[], bool] = lambda: True) -> Dict[str, Any]:
    """One evening: its readers asked with this model, its record stored as it goes. Returns the record.

    room is the money left of the total; ours says whether the run's lock is still its own, and is looked at before each call goes out.
    Raises OSError when the record cannot be stored, or when a call could not be marked as sent (or the lock was lost)."""
    size = len(source.first) + len(source.second)
    record: Dict[str, Any] = {"record_schema": 1, "kind": KIND, "model": model, "date": day, "reason": "started", "held_usd": []}
    one = threading.RLock()  # the readers are asked side by side, and each call is noted
    unmarked: List[bool] = []

    def save(fields: Any) -> None:
        with one:
            record.update(fields)
            record["written_at"] = datetime.now(timezone.utc).isoformat()
            if not run_record.write_run_record(store, revote_id(model, day), record):
                raise OSError("record not stored")

    def mark_sent() -> None:
        with one:
            if unmarked or not ours():  # after one call that could not be marked, or when the lock went to another run, none goes out
                unmarked.append(True)
                raise OSError("a call may not go out")
            sent = record.get("sent", 0)
            try:
                save({"sent": sent + 1})
            except OSError:
                record["sent"] = sent  # the call does not go out: the count stays what was stored
                unmarked.append(True)  # and the run stops after this evening
                raise

    looks = (roles.READERS, roles.AGAIN_READERS) if source.second_asked else (roles.READERS,)
    limit = call_limit(model)
    calls = len(roles.READERS) * len(looks)
    save({"named_count": size, "first_look": len(source.first), "second_look": len(source.second), "looks_asked": len(looks),
          "practice": dict(source.practice), "floor": measured.FLOOR, "thinking_level": _thinking_level(deps.base_guard, model)})
    guard = limits.NightGuard(deps.base_guard, lambda holds: save({"held_usd": holds}), room, call_usd=(limit,) * calls, night_usd=limit * calls)
    client = guard_genai_client(old._Marking(deps.raw_client, mark_sent), guard, request_timeout_seconds=night.REQUEST_SECONDS)
    asked = roles.Asked(client, voter=model, voter_tokens=VOTER_TOKENS)
    votes: Dict[str, Any] = {}
    again: Dict[str, Any] = {}
    try:
        votes = asked.votes(source.night, source.beside, source.first)
        if source.second_asked and _refusal(asked.said, roles.READERS):  # a refused first look would give a second look of other votes
            asked.said.update({name: "after_refusal" for name in roles.AGAIN_READERS})
        elif source.second_asked and (unmarked or any(asked.said.get(name) != "answered" for name in roles.READERS)):
            asked.said.update({name: "after_failure" for name in roles.AGAIN_READERS})  # the evening is short already: no more money on it
        elif source.second_asked:
            again = asked.votes(source.night, source.beside, source.second, again=True, first=len(source.first) + 1)
    except Exception:  # a fault around the votes leaves what was answered
        asked.said.update({name: "error" for name in (name for names in looks for name in names) if name not in asked.said})
    if unmarked:
        raise OSError("a call was not marked as sent")
    order, refused, counts = _decided(source, asked, votes, again, deps.reader)
    short = any(asked.said.get(name) not in ("answered", "after_refusal") for names in looks for name in names)
    reason = _refusal(asked.said, (*roles.READERS, *roles.AGAIN_READERS)) or ("short_of_readers" if short else "revoted")
    placed = order if reason == "revoted" else []
    chosen = next((n for n in placed if n == source.taken or n not in source.refused), "none")
    save({"reason": reason, "choice": chosen, "choice_checked": chosen != "none" and chosen == source.taken, "order": placed,
          "refused_by_readers": refused if placed else [], "counts": [{"place": n, **count} for n, count in enumerate(counts)] if placed else [],
          "readers_heard": {"first": len(votes), "second": len(again)}, "votes": _votes_kept(asked.answers), "roles": dict(asked.said),
          **{name: dict(used) for name, used in asked.used.items()},
          **({"refused_calls": dict(asked.refused)} if asked.refused else {}),
          "cost_usd": [str(cost) for cost in guard.costs()], "clean": guard.clean()})
    return record


# the run


def _stop_after(record: Mapping[str, Any]) -> Optional[int]:
    """Why the run should not go on after this evening, or None. One call that was refused is enough: the evening would be
    short of votes, and more of them would spoil the comparison."""
    said = list((record.get("roles") or {}).values())
    if record.get("clean") is False:
        return old.STOP_HOLD
    if record.get("reason") in REFUSALS or any(one in REFUSALS for one in said):
        return old.STOP_REFUSED
    # a reader that failed (a reply cut or short, a call that went wrong) leaves the evening short of its votes
    return old.STOP_FAILED if record.get("reason") == "short_of_readers" else None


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

    def renew() -> bool:
        """The lock with a time of now, so that unlock can tell a run that is still going from one that died. Only while it is
        still this run's, and checked again after the write (the store has no write that compares)."""
        return ours() and run_record.write_run_record(store, LOCK_ID, {"record_schema": 1, "kind": LOCK_ID, "token": token,
                                                                        "written_at": datetime.now(timezone.utc).isoformat()}) and ours()

    try:
        if "jamendo" in night.withdrawn.checked(store, count_needed=False).sources:
            counts["stopped"] = STOP_WITHDRAWN
        else:
            _revote_evenings(store, deps, model, sorted(days), max_usd, now, max_minutes, clock, counts, ours, renew)
    finally:
        if ours():
            store.delete_run_record(LOCK_ID)
    return counts


def _revote_evenings(store: Any, deps: Any, model: str, days: Sequence[str], max_usd: Decimal, now: Callable[[], datetime],
                     max_minutes: Decimal, clock: Callable[[], float], counts: Dict[str, int], ours: Callable[[], bool],
                     renew: Callable[[], bool]) -> None:
    began, today, evenings = clock(), now().astimezone(night.NEW_YORK).date(), rm.practice_evenings(store)
    try:
        _keep_total(store)
    except OSError:
        counts["stopped"] = old.STOP_UNSTORED
        return
    for day in days:
        before = store.load_run_record(revote_id(model, day))
        if before is not None and _blocks(before):
            continue
        try:
            source = read_source(store, day, evenings)
        except choice.Stop as stop:
            try:
                _start_over(store, model, day, before, stop.reason)
                _write(store, model, day, {"reason": stop.reason})
            except OSError:
                counts["stopped"] = old.STOP_UNSTORED
                return
            continue
        # The most that this evening may hold, as one: it is not started when that does not fit, so that no evening is cut short.
        needed = call_limit(model) * len(roles.READERS) * (2 if source.second_asked else 1)
        room = max_usd - counted(store)
        figure, ceiling = old.month_figure(deps.base_guard, today), old.month_ceiling(now())
        stop = (old.STOP_TIME if Decimal(str(clock() - began)) >= max_minutes * 60 else
                old.STOP_LOCKED if not ours() else
                old.STOP_MONTH if figure is None or ceiling is None or figure + min(max(room, Decimal("0")), needed) > ceiling else
                old.STOP_CAP if room < needed else None)
        if stop is None:
            try:
                if not renew():
                    raise OSError("the lock was not stored")
                _start_over(store, model, day, before)
                record = revote_evening(store, deps, model, day, source, room, ours)
                _keep_total(store)
            except OSError:
                stop = old.STOP_UNSTORED
            else:
                counts["evenings"] += 1
                counts["calls"] += len(record["held_usd"])
                stop = _stop_after(record)
        if stop:
            counts["stopped"] = stop
            return


def dry_lines(store: Any, deps: Any, model: str, days: Sequence[str], count: Callable[[str], int]) -> List[str]:
    """The sizes of the calls that run would make, counted by count(prompt) in tokens: no generate call, nothing stored."""
    if "jamendo" in night.withdrawn.checked(store, count_needed=False).sources:
        return [f"{LINE}dry stopped={STOP_WITHDRAWN}"]
    evenings, limit = rm.practice_evenings(store), call_limit(model)
    asked = unreadable = kept = over = 0
    sizes: List[int] = []
    hold = Decimal("0")
    for day in sorted(days):
        before = store.load_run_record(revote_id(model, day))
        if before is not None and _blocks(before):
            kept += 1
            continue
        try:
            prompts = reader_prompts(read_source(store, day, evenings))
        except choice.Stop:
            unreadable += 1
            continue
        asked += 1
        for prompt in prompts:
            sizes.append(count(prompt))
            held = _hold(model, sizes[-1])
            hold += held
            over += held * Decimal("1.1") > limit
    return [f"{LINE}dry evenings={asked} unreadable={unreadable} stored={kept} calls={len(sizes)} largest_tokens={max(sizes, default=0)} over_limit={over}",
            f"{LINE}dry hold_total={hold.quantize(Decimal('0.0001'))} limit_total={(limit * len(sizes)).quantize(Decimal('0.0001'))}"]


def report_lines(store: Any, days: Sequence[str], model: str) -> List[str]:
    """What is stored of these evenings, as numbers and fixed codes only, so that no text can leave."""
    records = [record for record in _stored(store) if record.get("model") == model and record.get("date") in days]

    def code(text: Any) -> str:
        return text if isinstance(text, str) and choice.CODE.fullmatch(text) else "other"

    def told(name: str, found: Sequence[Any]) -> str:
        said = collections.Counter(map(code, found))
        return f"{LINE}{name} " + (" ".join(f"{one}={said[one]}" for one in sorted(said)) or "none")

    tokens = max((count for record in records for count in (record.get("output_tokens") or {}).values() if type(count) is int), default=0)
    return [told("ended", [record.get("reason") for record in records]),
            told("calls_said", [said for record in records for said in (record.get("roles") or {}).values()]),
            f"{LINE}chose={sum(type(record.get('choice')) is int for record in records)} none={sum(record.get('choice') == 'none' for record in records)}",
            f"{LINE}largest_reply_tokens readers={tokens}"]


def _why_left_out(record: Mapping[str, Any], practice: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Why an evening cannot be exported, as a fixed word, or None when it can: it did not end as a revote, its practice record is
    gone, is not the one that was revoted (another time, another list of titles) or its floor changed, or its places do not fit.
    practice is the practice record as it stands now (None when absent); it is read only for an evening that ended as a revote."""
    if record.get("reason") != "revoted":
        text = record.get("reason")
        return text if isinstance(text, str) and choice.CODE.fullmatch(text) else "other"
    named = (practice or {}).get("titles_named")
    if not isinstance(named, list):
        return "practice_gone"
    if len(named) != record.get("named_count") or record.get("practice") != fingerprint(practice):
        return "titles_changed"
    if record.get("floor") != measured.FLOOR:
        return "floor_changed"
    places = [*record["order"], *([record["choice"]] if type(record["choice"]) is int else []), *(row["place"] for row in record["counts"])]
    return None if all(type(n) is int and 0 <= n < len(named) for n in places) else "places_out_of_range"


def export_rows(store: Any, model: str, left_out: Optional[collections.Counter] = None) -> Dict[str, Dict[str, Any]]:
    """The revoted evenings of one model, by evening, with the titles read from the practice record as it stands now: what a local
    scorer needs to deal reader sheets. An evening that did not end as a revote, whose practice record is gone or is not the one that
    was revoted (another time, another list of titles), or whose floor changed, is left out; left_out counts those by reason."""
    rows: Dict[str, Dict[str, Any]] = {}
    for record in sorted(_stored(store), key=lambda record: str(record.get("date"))):
        if record.get("model") != model:
            continue
        practice = store.load_run_record(rm.replay_id(record["date"], 0, True)) if record.get("reason") == "revoted" else None
        why = _why_left_out(record, practice)
        if why:
            if left_out is not None:
                left_out[why] += 1
            continue
        named = practice["titles_named"]
        rows[record["date"]] = {"model": model, "choice": named[record["choice"]] if type(record["choice"]) is int else "none",
                                "order": [named[n] for n in record["order"]], "counts": [{**row, "title": named[row["place"]]} for row in record["counts"]],
                                "readers_heard": record.get("readers_heard"), "choice_checked": record.get("choice_checked"),
                                "thinking_level": record.get("thinking_level")}
    return rows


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


def _stale(lock: Mapping[str, Any]) -> bool:
    """Whether a lock is older than the run's own time limit and a margin, so that no run can still be spending under it. A lock whose
    time cannot be read counts as old: a run writes a time before each evening, so a lock without one is not a run's own."""
    try:
        written = datetime.fromisoformat(str(lock["written_at"]))
        written = written if written.tzinfo else written.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - written).total_seconds() > (old.MAX_MINUTES + LOCK_MARGIN_MINUTES) * 60
    except Exception:
        return True


def _command(args: argparse.Namespace) -> Tuple[List[str], int]:
    if args.mode != "run" and os.environ.get("GITHUB_ACTIONS"):
        raise old.Refused(old.REFUSE_ACTIONS)
    if args.mode == "unlock":
        store = old._store()
        lock = store.load_run_record(LOCK_ID)
        if lock is not None and not _stale(lock):
            raise old.Refused(REFUSE_FRESH_LOCK)
        if lock is not None:
            store.delete_run_record(LOCK_ID)
        return [f"{LINE}unlocked={int(lock is not None)}"], 0
    model = _model(args.model)
    if args.mode == "export":
        out = rm._out(args.out_file)
        left_out: collections.Counter = collections.Counter()
        rows = export_rows(rm._firestore(), model, left_out)
        old._write_private(out, json.dumps(rows, indent=2, sort_keys=True) + "\n")
        why = [f"{LINE}dropped_because " + " ".join(f"{one}={left_out[one]}" for one in sorted(left_out))] if left_out else []
        return [f"{LINE}evenings={len(rows)} dropped={sum(left_out.values())}", *why], 0
    cap = _cap(args.max_usd) if args.mode == "run" else None
    days = rm._evenings(args.dates)
    store = rm._firestore()
    deps = rm._deps(store)
    if deps.raw_client is None or deps.base_guard is None:
        raise old.Refused(old.REFUSE_CLIENT)
    if args.mode == "dry":
        count = lambda prompt: deps.raw_client.models.count_tokens(model=model, contents=prompt).total_tokens  # noqa: E731
        return dry_lines(store, deps, model, days, count), 0
    counts = run_revote(store, deps, model, days, max_usd=cap, now=lambda: datetime.now(night.NEW_YORK))
    stopped = counts["stopped"]
    code = 3 if stopped in (old.STOP_UNSTORED, old.STOP_HOLD, old.STOP_LOCKED) else 1 if stopped else 0
    why = [f"{LINE}stopped_because={STOP_WORDS[stopped]}"] if stopped else []
    return [LINE + " ".join(f"{name}={count}" for name, count in counts.items()), *why, *report_lines(store, days, model)], code


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    runner = modes.add_parser("run")
    runner.add_argument("--max-usd", required=True)
    runner.add_argument("--model", required=True)
    runner.add_argument("dates", nargs="*")
    sizes = modes.add_parser("dry")
    sizes.add_argument("--model", required=True)
    sizes.add_argument("dates", nargs="*")
    export = modes.add_parser("export")
    export.add_argument("--model", required=True)
    export.add_argument("out_file")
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
