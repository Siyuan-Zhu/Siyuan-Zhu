#!/usr/bin/env python3
"""Replay the choice of music by measure on past nights, through the same code as the night's entry, publishing nothing.

run --max-usd N [--again] DATE... runs the given nights (or those in SOUND_REPLAY_DATES, comma separated) in date order, with
the model. N is a hard total in dollars over all starts of this command: a call counts with its true cost once its receipt is
there, else with its full hold, and a night that could not finish inside what is left is not started. It stores one private
record per night, with all that the choice was made from (search lines, short list, the nights beside it, each reader's
answers, votes, what was passed over, calls and tokens), and prints numbers only. A stored night is not asked again, except with --again: then each night is asked afresh under
a key of its own, once for each start and three times at most, so that one can count how often the piece changes.

run --max-usd N --rerun DATE... runs again a night whose run was killed before its end: one that is still waiting by the readers'
rule (no seconds, and not source_withdrawn), with every rerun before it waiting too. It writes a key of its own, rerun1 or rerun2
and no more, naming the key it supersedes, and never the plain key, whose holds stay in the total. A final night is refused and
nothing is written, and once a rerun exists a plain run leaves the night alone. It may take a lock older than 95 minutes, which the job's 90 cannot leave alive. night_record(store, day) gives
the readers the record to use.

run --month-usd N DATE is the way of the nightly music: one night, paid from a purse of its own. N is what the nights of that night's month may
cost together, limits.MONTH_USD at most. Such a record says paid_from "month". It never counts in the total of the tests above, and no test counts
in the month.

These records have a kind, a lock and a money total of their own: the nights of replay_music_choice.py are neither read nor
touched here. The month's ceiling is the same one.

run --practice ID... does the same for practice evenings (ids such as 2026-11-24-g3, at most 30 for a start): the nights come from the
stored evenings of kind music_practice, the rivals of an evening are the other evenings, and the records are of a kind of their own
(soundtrack_measured_practice), so that they are never a night, never tracks used lately, and never in the month's room. Their holds
count in the total and in max-usd all the same.

offline OUT_FILE DATE... runs nights by arithmetic alone: no model, and nothing is written to the store. export OUT_FILE writes
the stored nights. Both files are readable by the owner only, and stand only outside a git checkout. forget deletes the stored
nights and keeps the sum they counted; it refuses while a lock exists. unlock deletes the lock alone, for one that a dead run left
behind. These four refuse to run in GitHub Actions.
"""
from __future__ import annotations

import argparse
import collections
import json
import logging
import os
import re
import secrets
import sys
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import choose_music as night
from scripts import replay_music_choice as old
from src.sound import candidates, catalogue, choice, limits, measured_night, panel, roles, withdrawn
from src.sound.measured import Night
from src.state_store import FirestoreStateStore
from src.zeitgeist import run_record
from src.zeitgeist.own_group import run_with_budget
from src.zeitgeist.spend_guard import guard_genai_client

KIND = "soundtrack_measured_replay"
LOCK_ID = f"{KIND}_lock"
# Practice evenings: their own records (never a night, never used lately, never in the month's room), made from the evenings that
# are stored under PRACTICE_SOURCE. Their holds count in the total beside those of the replayed nights.
PRACTICE_KIND = "soundtrack_measured_practice"
PRACTICE_SOURCE = "music_practice"
PRACTICE_ID = re.compile(r"2026-\d\d-\d\d(-g[1-9]\d?)?", re.ASCII)
PRACTICE_MOST = 30
# What forget leaves behind: the sum already counted, so the total outlives the nights it forgot.
KEPT_ID = f"{KIND}:forgotten"
MONTH_PURSE = "month"  # paid_from of a night that the monthly amount pays
# The total over all starts, for every paid music test together (counted spend plus what a run may still hold).
MAX_USD = Decimal("10.00")
AGAIN = 3
RERUN = 2
# A lock older than this was left by a run that the job's 90 minutes killed; only a rerun takes it.
DEAD_LOCK = timedelta(minutes=95)
# A night in which this many replies were cut off by their output limit stops the run: the limit is too low.
CUT_REPLIES = 2
LINE = "[replay_by_measure] "
# The numbers of the calls (their place in roles.CALLS) of the searcher and of the readers.
# The panel's own refusals: decoys without practice or in a wrong form, and jury-only beside --again or --rerun.
REFUSE_DECOYS, REFUSE_JURY_AGAIN = 11, 12
# What the panel's calls may hold in a night at most: a jury-only run starts only with that much left of the total.
PANEL_USD = panel.CALL_USD * panel.READERS
# How many nights with a vote quiet_share() looks back over.
VOTED_NIGHTS = 30
QUIET = ("none:none_fits", "none:all_barred")
PICKED_BY = re.compile(r"(panel|m11|none)[:-][a-z_]{1,40}", re.ASCII)
SEARCHER_CALLS = tuple(str(n) for n, name in enumerate(roles.CALLS, 1) if name.startswith("searcher"))
READER_CALLS = tuple(str(n) for n, name in enumerate(roles.CALLS, 1) if name.startswith("reader"))


def replay_id(day: str, again: int = 0, practice: bool = False, rerun: int = 0) -> str:
    """The key of a night. The date stands last, where the terms of the private parts look for it."""
    kind = PRACTICE_KIND if practice else KIND
    if again:
        return f"{kind}:again{again}:{day}"
    if rerun:
        return f"{kind}:rerun{rerun}:{day}"
    return f"{kind}:{day}"


def _final(record: Dict[str, Any]) -> bool:
    """The readers' rule: a night is final once its end wrote its seconds, or its source was withdrawn; else it is waiting."""
    return "seconds" in record or record.get("reason") == "source_withdrawn"


def _night(records: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Of one date's records, the one to read: the plain one when final, else the newest final rerun, else the plain one."""
    by_turn = {record.get("rerun", 0): record for record in records if not record.get("again")}
    plain = by_turn.get(0)
    if plain is None or _final(plain):
        return plain
    return next((by_turn[n] for n in sorted(by_turn, reverse=True) if n and _final(by_turn[n])), plain)


def night_record(store: Any, day: str) -> Optional[Dict[str, Any]]:
    """The record of a replayed night that readers should use, or None when the night was never run."""
    return _night([record for n in range(RERUN + 1) for record in [store.load_run_record(replay_id(day, rerun=n))] if record])


def _nights(records: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One record for each date, as night_record chooses it."""
    by_day: Dict[Any, List[Dict[str, Any]]] = collections.defaultdict(list)
    for record in records:
        by_day[record.get("date")].append(record)
    return [night for found in by_day.values() for night in [_night(found)] if night is not None]


def _rerun_turn(store: Any, day: str) -> Optional[int]:
    """The number of the next rerun of a night, or None when it may not run again: never run, final, or rerun twice already."""
    records = [store.load_run_record(replay_id(day, rerun=n)) for n in range(RERUN + 1)]
    turn = next((n for n, record in enumerate(records) if record is None), RERUN + 1)
    return turn if 0 < turn <= RERUN and not any(_final(record) for record in records[:turn]) else None


def _dead(lock: Optional[Dict[str, Any]], now: datetime) -> bool:
    """Whether the lock was written longer ago than any run can last; a lock without a readable time is alive."""
    try:
        return now - datetime.fromisoformat(lock["written_at"]) > DEAD_LOCK
    except (KeyError, TypeError, ValueError):
        return False


def _asked(record: Optional[Dict[str, Any]]) -> bool:
    """Whether a night is done and must not run again. One may run again if no call left and it was refused for spend, or if it
    never came to its choice and holds nothing, as a night without an edition does."""
    if record is None:
        return False
    if record.get("sent") or record.get("clean") is False:
        return True
    said = record.get("roles")
    return old._held(record) > 0 if said is None else "spend_refused" not in said.values()


def _stored(store: Any, practice: bool = False) -> List[Dict[str, Any]]:
    """The records of one kind: the replayed nights, or the practice evenings."""
    return store.load_run_records(kind=PRACTICE_KIND if practice else KIND, limit=old.RECORD_LIMIT)


def quiet_share(store: Any) -> Tuple[int, int]:
    """Of the newest VOTED_NIGHTS nights that the panel decided with the vote: how many ended without a piece, and how many they are."""
    voted = sorted((night for night in _nights(_stored(store)) if "fits" in (night.get("jury") or {})
                    and str(night.get("picked_by")) in ("panel-gemini", *QUIET)), key=lambda night: night["date"])
    newest = voted[-VOTED_NIGHTS:]
    return sum(night["picked_by"] in QUIET for night in newest), len(newest)


def _by_month(record: Optional[Dict[str, Any]]) -> bool:
    return (record or {}).get("paid_from") == MONTH_PURSE


def _counted_by_all(store: Any) -> Decimal:
    """What the replayed nights and the practice evenings count together: the total is over both. The nights that the month pays are not in it."""
    return sum((limits.counted(record) for practice in (False, True) for record in _stored(store, practice) if not _by_month(record)), Decimal("0"))


def month_costs(store: Any, day: str) -> List[Decimal]:
    """What each night of this night's month has counted in the month's purse, the newest last."""
    nights = [record for record in _stored(store) if _by_month(record) and str(record.get("date"))[:7] == day[:7]]
    return [limits.counted(record) for record in sorted(nights, key=lambda record: str(record["date"]))]


def practice_evenings(store: Any) -> Dict[str, Night]:
    """The stored practice evenings by their id; one that is not whole is left out."""
    found: Dict[str, Night] = {}
    for record in store.load_run_records(kind=PRACTICE_SOURCE, limit=old.RECORD_LIMIT):
        day, word, sentence, posts = (record.get(name) for name in ("date", "word", "sentence", "posts"))
        if (isinstance(day, str) and PRACTICE_ID.fullmatch(day) and isinstance(word, str) and word.strip() and isinstance(sentence, str)
                and isinstance(posts, list) and posts and all(isinstance(post, str) for post in posts)):
            found[day] = Night(word, sentence, tuple(posts), (), day)
    return found


def replay_night(store: Any, deps: Any, made: Any, day: str, history: Sequence[Dict[str, Any]], *, room: Optional[Decimal] = None,
                 again: int = 0, month_usd: Optional[Decimal] = None, keep: bool = True,
                 practice: Optional[Dict[str, Night]] = None, rerun: int = 0, decoy: Optional[str] = None,
                 vote: bool = False, by_month: bool = False) -> Dict[str, Any]:
    """One night through the night's own by_measure(). Returns its record, which is stored as it goes unless keep is False.

    history holds the replayed nights; the tracks of those before this night are not offered. room is the money left, and
    without it no model is asked. Raises OSError when the record cannot be stored.

    practice, when given, holds the practice evenings by id: the night is one of them, its rivals are the others, no track is
    held back, and the record is a practice record. The choice is given the plain date, the first ten characters of the id.

    rerun, when given, is the number of a rerun: the record has a key of its own and names the key it supersedes.

    After the choice the panel judges its candidates (jury_fields), and only then does the record get its seconds. decoy, a track id
    of the list, is one more candidate for the panel on a practice evening; a night refuses it.
    """
    is_practice = practice is not None
    if decoy and not is_practice:
        raise ValueError("a decoy is only for a practice evening")
    key = replay_id(day, again, is_practice, rerun)
    record: Dict[str, Any] = {"record_schema": 1, "kind": PRACTICE_KIND if is_practice else KIND, "date": day, "reason": "started", "held_usd": [],
                              **({"again": again} if again else {}), **({"paid_from": MONTH_PURSE} if by_month else {}),
                              **({"rerun": rerun, "supersedes": replay_id(day, rerun=rerun - 1)} if rerun else {})}
    one = threading.RLock()  # the readers are asked side by side, and each call is noted

    def save(fields: Any) -> None:
        with one:
            record.update(fields)
            record["written_at"] = datetime.now(timezone.utc).isoformat()
            if keep and not run_record.write_run_record(store, key, record):
                raise OSError("record not stored")

    def mark_sent() -> None:
        with one:
            save({"sent": record.get("sent", 0) + 1})

    taken = night.withdrawn.checked(store, count_needed=False)
    if "jamendo" in taken.sources:
        save({"reason": "source_withdrawn"})
        return record
    try:
        if is_practice and day not in practice:
            raise choice.Stop("no_evening")
        edition = None if is_practice else night.read_edition(store, day)
    except choice.Stop as stop:
        save({"reason": stop.reason})
        return record
    save({"catalogue": f"{made.model} {made.revision}", "month_usd": str(month_usd)})
    guard = client = None
    if room is not None:
        guard = limits.NightGuard(deps.base_guard, lambda holds: save({"held_usd": holds}), room,
                                  call_usd=roles.CALL_USD, night_usd=roles.NIGHT_USD, settles=True)
        client = guard_genai_client(old._Marking(deps.raw_client, mark_sent), guard, request_timeout_seconds=night.REQUEST_SECONDS)
    seen, began = night.Remembering(None), deps.clock()
    # The night has as many seconds as the real one, and the money that its guard has left.
    left, money = (lambda: night.TOTAL_SECONDS - (deps.clock() - began)), (guard.left if guard is not None else (lambda: Decimal("Infinity")))
    if is_practice:
        save({"chooser": measured_night.MEASURED})
        outcome = measured_night.choose(
            practice[day], [other for name, other in sorted(practice.items()) if name != day], made, reader=deps.reader, plays=deps.plays,
            used=set(), marks=taken.marks, day=day[:10], write_record=save, client=client, left=left, money=money, seen=seen)
    else:
        outcome = night.by_measure(store, deps, made, day, edition, history=history,
                                   marks=taken.marks, save=save, seen=seen, client=client, left=left, money=money)
    jury: List[Any] = []  # the panel's NightGuard, once it is made

    def judged() -> Dict[str, Any]:
        evening = practice[day] if is_practice else Night(edition.word, edition.phrase, tuple(edition.posts), edition.post_ids, day)
        used = set() if is_practice else measured_night.used_lately([r for r in history if not r.get("again")], day)
        client = None
        if guard is not None:
            held = list(record["held_usd"])
            jury.append(panel.admission(deps.base_guard, panel.left(room, sum(guard.costs(), Decimal("0"))),
                                        lambda holds: save({"held_usd": held + holds})))
            client = guard_genai_client(old._Marking(deps.raw_client, mark_sent), jury[0], request_timeout_seconds=night.REQUEST_SECONDS)
        return jury_fields(deps, made, record, candidates.rows(seen.titles, seen.judged, record), evening, day=day, used=used,
                           marks=taken.marks, client=client, decoy=decoy, vote=vote)

    save(_never_raising(judged))
    guards = [one for one in (guard, *jury) if one is not None]
    save({"title": outcome.title, "cost_usd": [str(cost) for one in guards for cost in one.costs()],
          "clean": all(one.clean() for one in guards), "seconds": round(deps.clock() - began, 1),
          **({"error_class": outcome.detail} if outcome.detail else {})})
    if keep:
        run_with_budget(lambda: night.keep_candidates(store, deps, key, record, seen), night.WRITE_SECONDS,
                        name="candidates")
    return record


def jury_fields(deps: Any, made: Any, record: Dict[str, Any], rows: Sequence[Dict[str, Any]], evening: Night, *, day: str,
                used: set, marks: Any, client: Any, decoy: Optional[str] = None, vote: bool = False) -> Dict[str, Any]:
    """The panel's fields for a night whose measured choice is in record: M11's first five candidates through M11's checks, then the
    panel. rows are the night's candidate rows (src/sound/candidates.py). day is the night's id: a practice evening's walk uses
    its plain date. Never raises: a fault leaves M11's pick, with its class."""
    def judged() -> Dict[str, Any]:
        if record.get("reason") != "chosen" or not record.get("track_id"):
            return {"jury": {"panel": "gemini", "model": panel.MODEL, "reason": "no_m11_pick"}, "picked_by": "m11:no_choice",
                    "checked_ok": []}
        live = {str(track["id"]): track for row in made.rows for track in row["tracks"]}
        check = panel.walk_check(ranking=record.get("ranking") or [], live=live, used=used, word=evening.word, day=day[:10],
                                 marks=marks, plays=deps.plays)
        checks = panel.checked(panel.ordered(str(record["track_id"]), rows), check)
        pieces = {one["track_id"]: panel.piece(live[one["track_id"]]) for one in checks if one["check"] == "ok"}
        extra = panel.piece(live[decoy]) if decoy in live else None
        fields = panel.judge(client, evening, day=day, checks=checks, pieces=pieces, m11_track=str(record["track_id"]), decoy=extra,
                             vote=vote)
        if decoy and extra is None:
            fields["jury"]["decoy_not_in_catalogue"] = decoy
        return fields

    return _never_raising(judged)


def _never_raising(judged: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
    """The panel's fields, or on any fault M11's pick standing with the fault's class."""
    try:
        return judged()
    except Exception as error:
        return {"jury": {"panel": "gemini", "model": panel.MODEL, "reason": "error", "error_class": type(error).__name__},
                "picked_by": "m11:panel_error", "checked_ok": []}


def _rejudgeable(record: Optional[Dict[str, Any]]) -> bool:
    """A final night with M11's pick whose panel has not picked (or never ran), and whose holds settled cleanly."""
    return (record is not None and "seconds" in record and record.get("reason") == "chosen" and bool(record.get("track_id"))
            and record.get("clean") is not False and str(record.get("picked_by") or "m11:").startswith("m11:"))


def _judged_night(store: Any, day: str, practice: bool = False) -> Tuple[str, Optional[Dict[str, Any]]]:
    """The key and record that a jury-only run judges: a practice evening's record, else the one night_record chooses."""
    if practice:
        key = replay_id(day, practice=True)
        return key, store.load_run_record(key)
    found = night_record(store, day)
    return replay_id(day, rerun=(found or {}).get("rerun", 0)), found


def rejudge_night(store: Any, deps: Any, made: Any, day: str, history: Sequence[Dict[str, Any]], *, room: Decimal,
                  practice: Optional[Dict[str, Night]] = None, decoy: Optional[str] = None, vote: bool = False) -> Dict[str, Any]:
    """The panel alone for a night whose measured record is final: no search and no call of M11. The record stays final all
    through: the panel's holds and sends go into it as they are made, after the night's own, and its fields and costs follow in
    one last save. While the holds outnumber the costs the record counts every hold in full, so a run cut short at any point
    leaves the night final and counted. The night's limit holds over both. Raises OSError when the record cannot be stored."""
    is_practice = practice is not None
    if decoy and not is_practice:
        raise ValueError("a decoy is only for a practice evening")
    key, found = _judged_night(store, day, is_practice)
    record = dict(found or {})
    one = threading.RLock()  # the readers are asked side by side, and each call is noted

    def save(fields: Any, drop: Sequence[str] = ()) -> None:  # the record in hand changes only once it is stored
        with one:
            fields = fields(record) if callable(fields) else fields
            whole = {name: value for name, value in {**record, **fields}.items() if name not in drop}
            whole["written_at"] = datetime.now(timezone.utc).isoformat()
            if not run_record.write_run_record(store, key, whole):
                raise OSError("record not stored")
            record.clear()
            record.update(whole)

    held = list(record.get("held_usd") or [])
    costs = record.get("cost_usd") if isinstance(record.get("cost_usd"), list) and len(record["cost_usd"]) == len(held) else held
    clean = record.get("clean", True)
    jury = None
    try:
        taken = night.withdrawn.checked(store, count_needed=False)
        evening = practice.get(day) if is_practice else night.read_edition(store, day)
        if "jamendo" in taken.sources or evening is None:
            raise choice.Stop("source_withdrawn" if evening is not None else "no_evening")
        evening = evening if is_practice else Night(evening.word, evening.phrase, tuple(evening.posts), evening.post_ids, day)
        jury = panel.admission(deps.base_guard, panel.left(room, limits.counted(record)), lambda holds: save({"held_usd": held + holds}))
        client = guard_genai_client(old._Marking(deps.raw_client, lambda: save(lambda now: {"sent": now.get("sent", 0) + 1})), jury,
                                    request_timeout_seconds=night.REQUEST_SECONDS)
        used = set() if is_practice else measured_night.used_lately([r for r in history if not r.get("again")], day)
        rows = (candidates.load(deps.candidate_store, key) or {}).get("rows") or []
        fields = jury_fields(deps, made, record, rows, evening, day=day, used=used, marks=taken.marks, client=client, decoy=decoy,
                             vote=vote)
        save({**fields, "jury_only": True, "cost_usd": [*map(str, costs), *(str(cost) for cost in jury.costs())],
              "clean": clean and jury.clean()}, drop=() if "picked_track_id" in fields else ("picked_track_id",))
    except choice.Stop as stop:
        save({"jury_skipped": stop.reason})
    except Exception as error:
        made_holds = (record.get("held_usd") or [])[len(held):]
        if made_holds:
            save({"cost_usd": [*map(str, costs), *made_holds], "clean": clean and jury is not None and jury.clean(),
                  "jury_error": type(error).__name__})
        if isinstance(error, OSError):
            raise
    return record


def _stop_after(record: Dict[str, Any]) -> Optional[int]:
    """Why the run should not go on after this night, or None."""
    said = list((record.get("roles") or {}).values())
    if record.get("clean") is False:
        return old.STOP_HOLD
    # One call refused beside others that were answered is a moment's trouble of the ledger; the next night asks the guard anew.
    if said.count("spend_refused") > 1 or ("spend_refused" in said and "answered" not in said):
        return old.STOP_REFUSED
    return old.STOP_CUT if said.count("reply_cut") >= CUT_REPLIES else None


def _failed(record: Dict[str, Any]) -> bool:
    said = list((record.get("roles") or {}).values())
    return record.get("reason") == "error" or ("call_failed" in said and "answered" not in said)


def run_replay(store: Any, deps: Any, dates: Sequence[str], *, max_usd: Decimal, now: Callable[[], datetime], again: bool = False,
               max_minutes: Decimal = old.DEFAULT_MINUTES, clock: Callable[[], float] = time.monotonic,
               practice: bool = False, rerun: bool = False, log: Callable[[str], None] = lambda line: None, jury_only: bool = False,
               decoys: Optional[Dict[str, str]] = None, vote: bool = False, by_month: bool = False) -> Dict[str, int]:
    """Replay each date not yet stored, or with again each date once more, or with rerun each waiting date once more, within
    max_usd over all starts; with jury_only, run the panel alone on each final night that M11 picked. Counts only; log takes a
    line for each rerun, each refused rerun, each night judged again and a dead lock taken.

    With practice the ids are those of practice evenings, and decoys may give one of them a decoy for the panel. With jury_only only
    the panel is asked, for each final night whose panel has not picked (rejudge_night). With vote a piece needs four in five of the
    panel's readers, or the night has no music. With by_month max_usd is for the nights of one month (month_costs)."""
    counts = {"nights": 0, "calls": 0, "stopped": 0}
    token = secrets.token_hex(8)

    def lock() -> Optional[bool]:
        return run_record.create_run_record(store, LOCK_ID, {"record_schema": 1, "kind": LOCK_ID, "token": token,
                                                             "written_at": datetime.now(timezone.utc).isoformat()})

    taken = lock()
    dead = store.load_run_record(LOCK_ID) if taken is False and rerun else None
    if dead is not None and _dead(dead, now()) and (store.load_run_record(LOCK_ID) or {}).get("token") == dead.get("token"):
        store.delete_run_record(LOCK_ID)
        log(f"{LINE}took_a_lock_older_than_the_job=1")
        taken = lock()
    if not taken:
        counts["stopped"] = old.STOP_UNSTORED if taken is None else old.STOP_LOCKED
        return counts

    def ours() -> bool:
        return (store.load_run_record(LOCK_ID) or {}).get("token") == token

    try:
        _replay_nights(store, deps, sorted(dates), max_usd, now, again, max_minutes, clock, counts, ours, practice, rerun, log,
                       jury_only, decoys or {}, vote, by_month)
    finally:
        if ours():
            store.delete_run_record(LOCK_ID)
    return counts


def _replay_nights(store: Any, deps: Any, dates: Sequence[str], max_usd: Decimal, now: Callable[[], datetime], again: bool,
                   max_minutes: Decimal, clock: Callable[[], float], counts: Dict[str, int], ours: Callable[[], bool],
                   practice: bool = False, rerun: bool = False, log: Callable[[str], None] = lambda line: None,
                   jury_only: bool = False, decoys: Optional[Dict[str, str]] = None, vote: bool = False, by_month: bool = False) -> None:
    began, today, failed = clock(), now().astimezone(night.NEW_YORK).date(), 0
    made = measured_night.whole(catalogue.load(deps.catalogue_store, today=today, model=deps.model, revision=deps.revision))
    evenings = practice_evenings(store) if practice else None
    for day in dates:
        if jury_only:
            key, found = _judged_night(store, day, practice)
            if not _rejudgeable(found) or _by_month(found):  # the total of the tests never pays for a night of the month
                continue
        elif rerun:
            turn = _rerun_turn(store, day)
            if turn is None:
                log(f"{LINE}rerun_refused={day}")
                continue
            key = replay_id(day, rerun=turn)
        elif not again and store.load_run_record(replay_id(day, rerun=1)) is not None:
            continue  # once a rerun exists, the night belongs to the reruns: a plain run would pick and pay for it twice
        else:
            turn = next((n for n in (range(1, AGAIN + 1) if again else (0,))
                         if not _asked(store.load_run_record(replay_id(day, n, practice)))), None)
            if turn is None:
                continue
            key = replay_id(day, turn, practice)
        # Before each night: the time, the lock, and the sum read again, over the replayed nights and the practice evenings.
        # A rerun has a key of its own, so the night it supersedes keeps its holds in the sum.
        stored = [] if practice else _nights(_stored(store))
        held_before = store.load_run_record(key) or {}
        own = limits.counted(held_before)
        spent = (sum(month_costs(store, day), Decimal("0")) if by_month else _counted_by_all(store)) - (own if _by_month(held_before) is by_month else 0)
        figure, cap = old.month_reading(deps.base_guard, today)
        # A night's own song starts only once its edition is out (night_music.due), so nothing is kept for that edition.
        room, ceiling = max_usd - spent, old.month_ceiling(now(), cap, edition_out=by_month and day == today.isoformat())
        room = min(room, limits.NIGHT_USD) if by_month else room  # one night never needs the whole month's rest under the ceiling
        stop = (old.STOP_TIME if Decimal(str(clock() - began)) >= max_minutes * 60 else
                old.STOP_LOCKED if not ours() else
                old.STOP_MONTH if figure is None or ceiling is None or figure + max(room, Decimal("0")) > ceiling else
                old.STOP_CAP if room < (own + PANEL_USD if jury_only else roles.NIGHT_USD) else None)
        if stop is None:
            held = len((store.load_run_record(key) or {}).get("held_usd") or []) if jury_only else 0
            try:
                if jury_only:
                    log(f"{LINE}rejudge={key}")
                    record = rejudge_night(store, deps, made, day, stored, room=room, practice=evenings, decoy=(decoys or {}).get(day),
                                           vote=vote)
                else:
                    if rerun:
                        log(f"{LINE}rerun={turn} supersedes={replay_id(day, rerun=turn - 1)}")
                    record = replay_night(store, deps, made, day, stored, room=room, month_usd=figure, practice=evenings,
                                          again=0 if rerun else turn, rerun=turn if rerun else 0, decoy=(decoys or {}).get(day), vote=vote,
                                          by_month=by_month)
            except OSError:
                stop = old.STOP_UNSTORED
            else:
                counts["nights"] += 1
                counts["calls"] += len(record["held_usd"]) - held
                failed = failed + 1 if _failed(record) else 0
                stop = _stop_after(record) or (old.STOP_FAILED if failed == old.FAILED_IN_A_ROW else None)
        if stop:
            counts["stopped"] = stop
            return


def report_lines(store: Any, days: Sequence[str], practice: bool = False) -> List[str]:
    """What is stored of these nights, as numbers and fixed codes only, so that no text can leave."""
    records = [record for record in _stored(store, practice) if record.get("date") in days]

    def code(text: Any) -> str:
        return text if isinstance(text, str) and choice.CODE.fullmatch(text) else "other"

    def told(name: str, found: Sequence[Any]) -> str:
        counted = collections.Counter(map(code, found))
        return f"{LINE}{name} " + (" ".join(f"{one}={counted[one]}" for one in sorted(counted)) or "none")

    def tokens(calls: Sequence[str]) -> int:
        return max((count for record in records for call in calls for count in [(record.get("output_tokens") or {}).get(call)]
                    if type(count) is int), default=0)

    picked = collections.Counter(text if isinstance(text, str) and PICKED_BY.fullmatch(text) else "other"
                                 for text in (record["picked_by"] for record in records if "picked_by" in record))
    first = {record["date"]: record for record in _nights(records)}
    pairs = [(first[record["date"]], record) for record in records if record.get("again") and record["date"] in first]
    same = sum(one.get("track_id") is not None and one.get("track_id") == two.get("track_id") for one, two in pairs)
    return [told("ended", [record.get("reason") for record in records]),
            told("chosen_by", [record["chosen_by"] for record in records if record.get("chosen_by")]),
            told("calls_said", [said for record in records for said in (record.get("roles") or {}).values()]),
            f"{LINE}again={len(pairs)} same_piece={same}",
            f"{LINE}picked_by " + (" ".join(f"{one}={count}" for one, count in sorted(picked.items())) or "none"),
            f"{LINE}largest_reply_tokens searcher={tokens(SEARCHER_CALLS)} readers={tokens(READER_CALLS)}"]


def export_rows(store: Any) -> List[Dict[str, Any]]:
    return sorted((record for practice in (False, True) for record in _stored(store, practice) if record.get("run_id") != KEPT_ID),
                  key=lambda record: (str(record.get("date")), record.get("again") or 0, record.get("rerun") or 0))


def offline_rows(store: Any, deps: Any, dates: Sequence[str], today: date) -> List[Dict[str, Any]]:
    """The nights by arithmetic alone, in date order. Nothing is written to the store."""
    made = measured_night.whole(catalogue.load(deps.catalogue_store, today=today, model=deps.model, revision=deps.revision))
    rows: List[Dict[str, Any]] = []
    for day in sorted(dates):
        rows.append(replay_night(store, deps, made, day, rows, keep=False))
    return rows


def forget(store: Any, parts: Any = None) -> int:
    """Delete the stored nights, but keep one record with the sum they counted. A night's private part goes before it. The nights that the
    month pays stay: they are the nights' own music.

    Raises Refused while a lock exists, and OSError, with nothing deleted, when the sum could not be kept."""
    if store.load_run_record(LOCK_ID) is not None:
        raise old.Refused(old.REFUSE_LOCKED)
    records = [record for practice in (False, True) for record in _stored(store, practice) if not _by_month(record)]
    total = sum((limits.counted(record) for record in records), Decimal("0"))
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


def _cap(text: str, most: Decimal = MAX_USD) -> Decimal:
    try:
        cap = Decimal(text)
    except ArithmeticError:
        raise old.Refused(old.REFUSE_CAP) from None
    if not cap.is_finite() or not 0 < cap <= most:
        raise old.Refused(old.REFUSE_CAP)
    return cap


def _days(given: Sequence[str]) -> List[str]:
    days = old._dates(given)
    if days is None:
        raise old.Refused(old.REFUSE_DATES)
    return days


def _evenings(given: Sequence[str]) -> List[str]:
    """The ids of practice evenings, as the nights come in: from the command or from the environment, one to PRACTICE_MOST."""
    names = [name.strip() for name in (list(given) or os.environ.get(old.DATES_ENV, "").split(",")) if name.strip()]
    days = sorted(set(names))
    if not 1 <= len(days) <= PRACTICE_MOST or not all(PRACTICE_ID.fullmatch(day) for day in days):
        raise old.Refused(old.REFUSE_DATES)
    return days


def _decoys(text: str, practice: bool) -> Dict[str, str]:
    """The decoys of practice evenings, given as ID=TRACK,ID=TRACK: one track id for each evening, and none without practice."""
    if not text.strip():
        return {}
    pairs = [part.strip().split("=") for part in text.split(",") if part.strip()]
    found = dict((pair[0].strip(), pair[1].strip()) for pair in pairs if len(pair) == 2)
    if (not practice or len(found) != len(pairs)
            or not all(PRACTICE_ID.fullmatch(day) and re.fullmatch(r"[0-9]{1,12}", track) for day, track in found.items())):
        raise old.Refused(REFUSE_DECOYS)
    return found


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
        if args.rerun and (args.again or args.practice):  # a rerun is of a replayed night alone, never beside again
            raise old.Refused(old.REFUSE_DATES)
        if args.jury_only and (args.again or args.rerun):
            raise old.Refused(REFUSE_JURY_AGAIN)
        decoys = _decoys(args.decoys, args.practice)
        by_month = args.month_usd is not None
        if by_month and (args.again or args.practice or args.rerun or args.jury_only or args.decoys):
            raise old.Refused(old.REFUSE_DATES)
        cap = _cap(args.month_usd, limits.MONTH_USD) if by_month else _cap(args.max_usd)
        days = (_evenings if args.practice else _days)(args.dates)
        if by_month and len(days) != 1:
            raise old.Refused(old.REFUSE_DATES)
        if not set(decoys) <= set(days):
            raise old.Refused(REFUSE_DECOYS)
        store = _firestore()
        deps = _deps(store)
        if deps.raw_client is None or deps.base_guard is None:
            raise old.Refused(old.REFUSE_CLIENT)
        said: List[str] = []
        counts = run_replay(store, deps, days, max_usd=cap, again=args.again, practice=args.practice, rerun=args.rerun,
                            now=lambda: datetime.now(night.NEW_YORK), log=said.append, jury_only=args.jury_only, decoys=decoys,
                            vote=args.vote, by_month=by_month)
        stopped = counts["stopped"]
        code = 3 if stopped in (old.STOP_UNSTORED, old.STOP_HOLD, old.STOP_LOCKED) else 1 if stopped else 0
        lines = [LINE + " ".join(f"{name}={count}" for name, count in counts.items()), *said, *report_lines(store, days, args.practice)]
        if args.rerun and sum(line.startswith(f"{LINE}rerun_refused=") for line in said) == len(days):
            lines.append("::warning::every night of this rerun was refused: none was waiting")
        return lines, code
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
    money = runner.add_mutually_exclusive_group(required=True)
    money.add_argument("--max-usd")
    money.add_argument("--month-usd")
    runner.add_argument("--again", action="store_true")
    runner.add_argument("--practice", action="store_true")
    runner.add_argument("--rerun", action="store_true")
    runner.add_argument("--jury-only", action="store_true")
    runner.add_argument("--vote", action="store_true")
    runner.add_argument("--decoys", default="")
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
            except withdrawn.Unsure as unsure:  # its reason is a fixed word; nothing of the store's own text
                lines, code = [f"{LINE}refused={unsure.reason}"], 2
            except BaseException as failure:  # the class only: its text may hold what must not leave
                lines, code = [f"{LINE}failed=1 error={type(failure).__name__}"], 3
    finally:
        logging.disable(logging.NOTSET)
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
